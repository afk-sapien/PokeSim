"""The same reload is not repeated.

The first reload out of a battle that cannot end stays as it was, and so does the ladder of saves: a recent
save, then inside the League its entry save, each tried once. When the same battle comes back with no
progress since a reload, and the next reload would go to the same save, the stretch ends at once, the way
the reload cap ends it: the goal is given up when there is one to give up, and the run holds otherwise,
with one capture. A Red run reloaded the same League battle 40 times in one stretch this way, and a Blue
run the same Route 7 battle 9 times.
"""
from contextlib import nullcontext
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim.emulator import MAPS, Emulator
from pokesim.gen2.emulator import Emulator as Gen2Emulator
from pokesim.play_clock import PlayClock
from pokesim.runtime import capture
from pokesim.runtime.emulator import LEAGUE_CHECKPOINT
from pokesim.runtime.supervision import (CANNOT_END, GIVE_UP, GRACE_FRAMES, HOLD, HOLD_TITLE, KEY, MAX_RELOADS,
                                         NEVER_ENDED, RELOAD, Supervisor, battle_key, hold_report)
from test_league_call_off import crystal_league, red_league
from test_supervision import never, pokemon, seen

SAVE, ENTRY = Path('auto-v1-1.state'), Path(LEAGUE_CHECKPOINT)
# A room inside the League, and a map outside it.
LORELEI, TOWER_4F = MAPS['LORELEIS_ROOM'], MAPS['POKEMON_TOWER_4F']


def battle(map=0xF7, kind=2, foe=7, species=14):
    """The battle a reload reads from the snapshot, as climb asks for it: by default a trainer battle in
    one League room."""
    snapshot = SimpleNamespace(map=map, in_battle=kind, trainer_class=foe if kind == 2 else None,
                               enemy_species=species)
    return lambda: battle_key(snapshot)


def trip(supervisor, why, give_up=never, at=None):
    """One guard trip for ``why`` in the battle ``at`` (by default battle()), whose save loads when the
    rung is a reload, as the emulators load it."""
    rung = supervisor.climb(why, give_up, battle=at or battle())
    supervisor.loaded(rung)
    return rung


def test_the_same_battle_after_a_reload_that_changed_nothing_ends_the_stretch():
    gave_up = []
    supervisor = Supervisor()
    assert trip(supervisor, CANNOT_END).kind == RELOAD
    rung = trip(supervisor, NEVER_ENDED, lambda: gave_up.append(1) or True)
    assert (rung.kind, rung.reloads, gave_up) == (GIVE_UP, 1, [1])
    assert (supervisor.reloads, supervisor.battle) == (0, None)
    # With nothing to give up, it holds and says so once, as at the cap.
    supervisor = Supervisor()
    trip(supervisor, NEVER_ENDED)
    rungs = [trip(supervisor, CANNOT_END, lambda: False) for _ in range(2)]
    assert [(rung.kind, rung.first, rung.repeat) for rung in rungs] == [(HOLD, True, True), (HOLD, False, True)]
    assert supervisor.reloads == 1 and supervisor.stalled


def test_a_reload_whose_save_never_loaded_is_no_repeat():
    supervisor = Supervisor()
    assert supervisor.climb(CANNOT_END, never, battle=battle()).kind == RELOAD
    assert trip(supervisor, CANNOT_END).kind == RELOAD
    assert trip(supervisor, CANNOT_END, lambda: False).kind == HOLD


def test_another_battle_another_cause_or_progress_reloads_as_before():
    supervisor = Supervisor()
    trip(supervisor, CANNOT_END)
    # Another trainer, a wild battle and another map are other battles.
    for other in (battle(foe=8), battle(kind=1), battle(map=0xF6)):
        assert trip(supervisor, CANNOT_END, at=other).kind == RELOAD
    # A reload for another cause is no battle reload, and the battle before it is still the last one.
    assert trip(supervisor, 'stuck', at=battle(map=0xF6)).kind == RELOAD
    assert trip(supervisor, CANNOT_END, lambda: False, at=battle(map=0xF6)).kind == HOLD
    # In a wild battle the foe's species tells two battles on one map apart.
    supervisor = Supervisor()
    trip(supervisor, CANNOT_END, at=battle(kind=1, species=14))
    assert trip(supervisor, CANNOT_END, at=battle(kind=1, species=15)).kind == RELOAD
    assert trip(supervisor, CANNOT_END, lambda: False, at=battle(kind=1, species=15)).kind == HOLD
    # Progress since the reload starts the ladder again, and the battle goes with it.
    supervisor = Supervisor()
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    trip(supervisor, CANNOT_END)
    assert supervisor.progressed(seen(pokemon(1000)), 3, 0) and supervisor.battle is None
    assert trip(supervisor, CANNOT_END).kind == RELOAD


def test_the_battle_is_kept_across_a_restart_and_put_back_by_a_lost_boss_attempt(tmp_path):
    from pokesim.store import Store
    store = Store(tmp_path / 'adventure')
    trip(Supervisor(store), CANNOT_END)
    assert trip(Supervisor(store), CANNOT_END, lambda: False).kind == HOLD
    # The wins on the way back to a boss are no progress, so the loss puts the battle back with the count.
    supervisor = Supervisor()
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    trip(supervisor, CANNOT_END)
    supervisor.watch_boss(True, False)
    supervisor.progressed(seen(pokemon(1000)), 3, 0)
    supervisor.lost()
    assert trip(supervisor, CANNOT_END, lambda: False).kind == HOLD


def kept(monkeypatch):
    """The bundles the run keeps, by kind and reason."""
    bundles = []
    monkeypatch.setattr(capture, 'keep', lambda host, kind, why='', now=None: bundles.append((kind, why)))
    return bundles


def red(monkeypatch, map):
    """A Red run in a trainer battle on ``map``, the saves its reloads go to (True for the League entry
    save, False for a recent one) and the bundles it keeps."""
    from pokesim.events import RunMemory
    from pokesim.policies.strategic import StrategicPolicy
    from test_events import snap
    saves, bundles = [], kept(monkeypatch)
    emu = Emulator.__new__(Emulator)
    emu.policy, emu.supervisor, emu.play_clock, emu.store = StrategicPolicy(7), Supervisor(), PlayClock(), Mock()
    emu.snapshot = snap(frame=1000, map=map, in_battle=2, opponent=200 + 7, enemy_species=14)
    emu.frame, emu.reloads, emu.adventure_seed, emu.input_epoch, emu.mem = 1000, 0, 7, 0, RunMemory()
    emu._handle_events = lambda events, snapshot: None
    emu._restore_first_valid = lambda candidates: candidates[0]
    emu._tick, emu._state_bytes = lambda frames: None, lambda: b''
    monkeypatch.setattr(Emulator, '_league_entry', lambda self: ENTRY)
    monkeypatch.setattr(Emulator, '_reload_saves', lambda self, since, league, why: saves.append(league) or (
        [SAVE], [ENTRY, SAVE] if league else [SAVE], ENTRY if league else SAVE, ENTRY if league else None))
    return emu, saves, bundles


def test_red_reloads_a_battle_nobody_can_end_once_then_holds_with_one_capture(monkeypatch):
    emu, saves, bundles = red(monkeypatch, LORELEI)
    Emulator._unstick(emu, 0, CANNOT_END)
    assert saves == [True] and emu.reloads == 1
    # The reload went to the League entry save and brought the same battle back, so the next guard trips hold.
    for _ in range(3):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert saves == [True] and bundles == [('repeat', NEVER_ENDED)] and emu.supervisor.stalled


def test_red_outside_the_league_has_one_save_and_ends_at_the_second_reload(monkeypatch):
    emu, saves, bundles = red(monkeypatch, TOWER_4F)
    for _ in range(3):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert saves == [False] and bundles == [('repeat', NEVER_ENDED)] and emu.supervisor.stalled


def test_red_in_the_league_tries_a_recent_save_then_the_entry_save_once_each(monkeypatch):
    emu, saves, bundles = red(monkeypatch, LORELEI)
    for _ in range(4):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert saves == [False, True] and bundles == [('repeat', NEVER_ENDED)] and emu.supervisor.stalled


def test_red_a_refused_reload_is_not_a_reload_that_changed_nothing(monkeypatch):
    # Every save predates a completed trade the first time, so that reload loads nothing and the run
    # plays on. The same battle at the next guard trip reloads, and only after a save loaded does it hold.
    emu, saves, bundles = red(monkeypatch, TOWER_4F)
    refused, loads = [True], []
    monkeypatch.setattr(Emulator, '_reload_saves', lambda self, since, league, why: saves.append(league) or (
        ([SAVE], [], None, None) if refused and refused.pop() else ([SAVE], [SAVE], SAVE, None)))
    emu._restore_first_valid = loads.append
    for _ in range(3):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert saves == [False, False] and len(loads) == 1 and bundles == [('repeat', NEVER_ENDED)]


@pytest.mark.parametrize('first', ['absent', 'fails'])
def test_a_league_entry_save_the_last_restart_could_not_load_is_still_tried(first):
    # A restart asks for the League entry save, and a recent save loads instead when the entry save is not
    # written yet or fails to load. The ladder keeps the save that loaded, so once the entry save can load
    # the next restart goes to it. A first League run, with nothing to give up, holds only after that.
    def entry(stall):
        return first if stall == 0 else 'ok'
    steps, supervisor, _ = red_league(CANNOT_END, project=False, wins=0, same=True, entry=entry)
    assert steps == ['reload', 'restart', 'hold'] and supervisor.exhausted
    steps, supervisor = crystal_league(CANNOT_END, same=True, held='story', entry=entry)
    assert steps == ['reload', 'restart', 'hold'] and supervisor.exhausted


def test_a_league_run_whose_entry_save_cannot_load_reloads_to_the_cap_as_before():
    # Inside the League only a restart from the entry save calls the run off. With no entry save that can
    # load, every reload goes to a recent save, and a hold would last until new progress came. So the
    # ladder climbs to its cap as it did before: the run held after its first reload instead.
    def absent(stall):
        return 'absent'
    steps, supervisor, _ = red_league(CANNOT_END, project=False, wins=0, same=True, entry=absent)
    assert 'restart' not in steps and steps.count('reload') == MAX_RELOADS and supervisor.exhausted
    steps, supervisor = crystal_league(CANNOT_END, same=True, entry=absent)
    assert 'restart' not in steps and steps.count('reload') == MAX_RELOADS and not supervisor.exhausted


def test_the_cap_with_an_entry_save_that_fails_to_load_holds_as_the_cap(monkeypatch, caplog):
    # An entry save whose metadata reads but whose body fails sends every League reload to a recent save, the
    # save the ladder asks for at the cap of 12 too. The hold there is the cap, logged as on main and kept
    # with no repeat capture. It was kept and logged as a repeat.
    bundles = kept(monkeypatch)
    steps, supervisor, _ = red_league(CANNOT_END, project=False, wins=0, same=True, entry=lambda stall: 'fails')
    assert steps.count('reload') == MAX_RELOADS and supervisor.exhausted and bundles == []
    assert f'{MAX_RELOADS} reloads did not help' in caplog.text
    supervisor = Supervisor()
    for _ in range(MAX_RELOADS):
        supervisor.loaded(supervisor.climb(CANNOT_END, never, battle=battle(), in_league=lambda: True), entry=False)
    rung = supervisor.climb(CANNOT_END, lambda: False, battle=battle(), in_league=lambda: True)
    assert (rung.kind, rung.reloads, rung.first, rung.repeat) == (HOLD, MAX_RELOADS, True, False)


@pytest.mark.parametrize('held', ['league_loop', 'story'])
def test_a_crystal_league_repeat_keeps_one_capture_whether_it_is_called_off_or_holds(monkeypatch, held):
    # A postgame League run that meets the same battle goes back to its entry save once more and is called
    # off there, and a first League run holds. Either way the repeat keeps exactly one capture. The call-off
    # kept none.
    bundles = kept(monkeypatch)
    steps, _ = crystal_league(CANNOT_END, same=True, held=held)
    assert steps[-1] == ('called off' if held == 'league_loop' else 'hold')
    assert bundles == [('repeat', CANNOT_END)]


def test_a_league_attempt_given_up_for_the_same_battle_starts_the_restart_count_again():
    # A Red rematch given up because the same battle came back ends that League attempt, as a call-off
    # does, so the next rematch counts its restarts from the start. The count was kept instead, and the
    # third rematch was called off at its first restart, before its entry save loaded.
    supervisor = Supervisor()
    for _ in range(3):
        steps, _, abandoned = red_league(same=True, supervisor=supervisor)
        assert steps == ['reload', 'restart', 'give up'] and len(abandoned) == 1
        assert supervisor.league == (1, 0)


def test_gold_reloads_a_battle_nobody_can_end_once_then_holds_with_one_capture(monkeypatch):
    from test_gen2_park import SAVE as GEN2_SAVE
    from test_gen2_park import hunting
    bundles = kept(monkeypatch)
    snapshot = SimpleNamespace(valid=True, started=True, map_name='Route 32', map=0x1A01, in_battle=2, trainer_class=27,
                               enemy_species=92, hall_of_fame_count=0)
    emu, loaded, _ = hunting(snapshot=snapshot, stuck_frame=100000, battle_frame=99000)
    emu.policy.hopeless_battle = lambda snapshot: True
    Gen2Emulator._check_guards(emu)
    assert loaded == [GEN2_SAVE] and emu.supervisor.reloads == 1
    for _ in range(3):
        emu.frame += 3600
        emu.stuck_frame = emu.battle_frame = emu.frame
        Gen2Emulator._check_guards(emu)
    assert loaded == [GEN2_SAVE] and bundles == [('repeat', CANNOT_END)] and emu.supervisor.stalled


def holding(supervisor, at=None, place='Route 22', played=None):
    """One guard trip that holds in the battle ``at`` (by default battle()) at ``place``, with the PlayClock
    at ``played`` frames. A row the hold asks for is written, as a worker writes it."""
    rung = supervisor.climb(CANNOT_END, lambda: False, battle=at or battle(), place=lambda: place,
                            played=lambda: played)
    supervisor.wrote(rung)
    return rung


def fighting(*party):
    """A reading in a trainer battle that achieves nothing new."""
    return SimpleNamespace(**vars(seen(*party)), in_battle=2)


def test_a_held_battle_gets_one_journal_row_and_the_status_names_it_until_it_ends():
    # Neither the status nor the journal named the battle a hold left the run in. Each guard trip while
    # held asks the ladder again, and adds no row.
    supervisor = Supervisor()
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    trip(supervisor, CANNOT_END)
    rungs = [holding(supervisor) for _ in range(3)]
    assert [(rung.kind, rung.row) for rung in rungs] == [(HOLD, battle()()), (HOLD, None), (HOLD, None)]
    hold = {'kind': 'trainer', 'place': 'Route 22'}
    supervisor.progressed(fighting(pokemon(900)), 3, 0)
    assert supervisor.hold == hold and supervisor.progress(None, 0, 0)['hold'] == hold
    assert hold_report(hold) == (HOLD_TITLE, 'Reloading again would only replay the trainer battle at Route 22, '
                                             'so the run stays in it and tries again after one game hour.')
    # The battle ends, and the status stops naming it. The same battle held again adds no row.
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    assert supervisor.hold is None and supervisor.progress(None, 0, 0)['hold'] is None
    assert not holding(supervisor).row and supervisor.hold == hold
    # Another battle held adds one.
    wild = battle(kind=1)
    trip(supervisor, CANNOT_END, at=wild)
    assert holding(supervisor, wild, 'Route 2').row and supervisor.hold == {'kind': 'wild', 'place': 'Route 2'}
    # New progress starts the count again, so the first battle held after it gets a row again.
    supervisor.progressed(seen(pokemon(1000)), 3, 0)
    assert supervisor.hold is None
    trip(supervisor, CANNOT_END)
    assert holding(supervisor).row


def test_the_held_battle_is_kept_across_a_restart_and_a_give_up_clears_it(tmp_path):
    from pokesim.store import Store
    store = Store(tmp_path / 'adventure')
    trip(Supervisor(store), CANNOT_END)
    assert holding(Supervisor(store)).row
    supervisor = Supervisor(store)
    assert supervisor.hold == {'kind': 'trainer', 'place': 'Route 22'}
    # A worker restart in the same battle adds no row.
    assert not holding(supervisor).row
    supervisor.reset()
    assert Supervisor(store).hold is None


def test_a_hold_tries_once_more_after_one_game_hour_and_then_waits_anew():
    # The live Route 22 hold lasted 45.6 hours, about 3,200 game hours, until an owner restart. A hold now
    # waits one game hour of played frames, then gives one reload rung to the save a reload would go to.
    supervisor = Supervisor()
    trip(supervisor, CANNOT_END)
    assert holding(supervisor, played=1000).kind == HOLD and supervisor.until == 1000 + GRACE_FRAMES
    assert holding(supervisor, played=1000 + GRACE_FRAMES - 1).kind == HOLD
    rung = holding(supervisor, played=1000 + GRACE_FRAMES)
    # The rung keeps the count, so no third-reload report fires again, and the reload goes to the same save.
    assert (rung.kind, rung.reloads, rung.report, rung.battle) == (RELOAD, 1, False, [battle()(), False])
    assert supervisor.until is None and supervisor.exhausted and supervisor.retried
    supervisor.loaded(rung)
    # The same battle comes back: the hold starts again with no log line, capture or row, and a new deadline.
    again = holding(supervisor, played=2 * GRACE_FRAMES)
    assert (again.kind, again.first, again.row) == (HOLD, False, None) and supervisor.until == 3 * GRACE_FRAMES


def test_a_deadline_goes_with_progress_a_give_up_a_call_off_and_the_held_battles_end():
    def held():
        supervisor = Supervisor()
        supervisor.progressed(seen(pokemon(900)), 3, 0)
        trip(supervisor, CANNOT_END)
        holding(supervisor, played=1000)
        assert supervisor.until is not None
        return supervisor
    supervisor = held()
    supervisor.progressed(seen(pokemon(1000)), 3, 0)
    assert supervisor.until is None
    supervisor = held()
    supervisor.reset()
    assert supervisor.until is None
    supervisor = held()
    assert supervisor.call_off_league(0, lambda: True, now=True) and supervisor.until is None
    # The held battle ends, and a hold of the same battle later waits a full grace period from there.
    supervisor = held()
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    assert supervisor.until is None
    assert holding(supervisor, played=10 ** 6).kind == HOLD and supervisor.until == 10 ** 6 + GRACE_FRAMES


def test_a_hold_outside_a_battle_keeps_its_deadline_through_any_battle():
    # A hold at the cap outside a battle has no battle to end, so only progress, a give-up or a call-off clear it.
    supervisor = Supervisor()
    for _ in range(MAX_RELOADS):
        supervisor.climb('stuck', never)
    assert supervisor.climb('stuck', lambda: False, played=lambda: 1000).kind == HOLD
    supervisor.progressed(fighting(pokemon(900)), 3, 0)
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    rung = supervisor.climb('stuck', lambda: False, played=lambda: 1000 + GRACE_FRAMES)
    assert (rung.kind, rung.reloads, rung.battle) == (RELOAD, MAX_RELOADS, None)


def test_a_deadline_never_reloads_a_battle_its_hold_was_not_in():
    # A deadline outlived the hold that set it: a battle held after a cap hold outside a battle, or a battle an
    # owner load went to straight from the held one, took the old deadline and reloaded at its first hold.
    supervisor = Supervisor()
    for _ in range(MAX_RELOADS):
        supervisor.climb('stuck', never)
    assert supervisor.climb('stuck', lambda: False, played=lambda: 1000).kind == HOLD
    rung = holding(supervisor, played=1000 + GRACE_FRAMES)
    assert rung.kind == HOLD and supervisor.until == 1000 + 2 * GRACE_FRAMES
    # Straight into another battle, with no reading outside a battle between them.
    other = battle(foe=8)
    rung = holding(supervisor, other, played=1000 + 2 * GRACE_FRAMES)
    assert rung.kind == HOLD and supervisor.until == 1000 + 3 * GRACE_FRAMES
    # A trip for another reason in that battle is the same hold, and past its deadline the hold tries once more.
    assert supervisor.climb('stuck', lambda: False, battle=other, played=lambda: 1000 + 3 * GRACE_FRAMES - 1).kind == HOLD
    assert holding(supervisor, other, played=1000 + 3 * GRACE_FRAMES).kind == RELOAD


@pytest.mark.parametrize('why', ['game state glitched', 'a menu task kept failing'])
def test_a_hold_for_any_reason_waits_out_the_deadline_of_the_battle_it_is_in(why):
    # The deadline's battle came from the reason alone. An owner load straight into another battle, then a
    # first trip there for a reason that is no battle's, spent the first battle's deadline in it. A trip for
    # such a reason inside a battle set a deadline with no battle, which outlived that battle.
    def capped():
        supervisor = Supervisor()
        supervisor.progressed(seen(pokemon(900)), 3, 0)
        for _ in range(MAX_RELOADS):
            supervisor.climb('stuck', never)
        return supervisor

    def trip_at(supervisor, played, at=lambda: None):
        return supervisor.climb(why, lambda: False, battle=at, played=lambda: played)
    supervisor = capped()
    holding(supervisor, played=1000)
    other = battle(foe=8)
    assert trip_at(supervisor, 1000 + GRACE_FRAMES, other).kind == HOLD
    assert supervisor.until == 1000 + 2 * GRACE_FRAMES
    # A deadline set in a battle for such a reason goes with that battle, to a trip outside any battle.
    supervisor = capped()
    assert trip_at(supervisor, 1000, battle()).kind == HOLD
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    assert trip_at(supervisor, 1000 + GRACE_FRAMES).kind == HOLD
    assert supervisor.until == 1000 + 2 * GRACE_FRAMES
    # And to a later battle that looks the same.
    supervisor = capped()
    assert trip_at(supervisor, 1000, battle()).kind == HOLD
    supervisor.progressed(seen(pokemon(900)), 3, 0)
    supervisor.progressed(fighting(pokemon(900)), 3, 0)
    assert trip_at(supervisor, 1000 + GRACE_FRAMES, battle()).kind == HOLD
    assert supervisor.until == 1000 + 2 * GRACE_FRAMES


def test_a_retry_at_the_cap_inside_the_league_restarts_from_the_entry_save():
    # A first League run that meets other foes reaches the cap with its entry save there. The retry at the
    # deadline took a recent save, so the entry save and the call-off that only follows it were skipped.
    def agatha(foe):
        return lambda: [MAPS['AGATHAS_ROOM'], 2, foe]
    supervisor = Supervisor()
    for foe in range(2, 2 + MAX_RELOADS):
        supervisor.climb(NEVER_ENDED, never, battle=agatha(foe), in_league=lambda: True)
    rung = supervisor.climb(NEVER_ENDED, lambda: False, battle=agatha(1), in_league=lambda: True, played=lambda: 0)
    assert rung.kind == HOLD and supervisor.until == GRACE_FRAMES
    rung = supervisor.climb(NEVER_ENDED, lambda: False, battle=agatha(1), in_league=lambda: True,
                            played=lambda: GRACE_FRAMES)
    assert (rung.kind, rung.league, rung.battle) == (RELOAD, True, [agatha(1)(), True])
    # Outside the League, or with no entry save, the retry takes the save a reload would.
    for inside, entry in [(False, True), (True, False)]:
        supervisor = Supervisor()
        for foe in range(2, 2 + MAX_RELOADS):
            supervisor.climb(NEVER_ENDED, never, battle=agatha(foe))
        supervisor.climb(NEVER_ENDED, lambda: False, battle=agatha(1), played=lambda: 0)
        rung = supervisor.climb(NEVER_ENDED, lambda: False, battle=agatha(1), in_league=lambda: inside,
                                entry=lambda: entry, played=lambda: GRACE_FRAMES)
        assert (rung.kind, rung.league) == (RELOAD, False)
    # The Red worker restarts from the entry save, where the call-off has its turn.
    supervisor = Supervisor()
    for foe in range(2, 2 + MAX_RELOADS):
        supervisor.climb(NEVER_ENDED, never, battle=agatha(foe), in_league=lambda: True)
    supervisor.climb(NEVER_ENDED, lambda: False, battle=agatha(1), in_league=lambda: True, played=lambda: 0)
    steps, _, _ = red_league(project=False, wins=0, stalls=1, same=True, supervisor=supervisor, played=GRACE_FRAMES)
    assert steps == ['restart']


def test_a_counted_reload_or_park_ends_the_hold_and_its_deadline():
    # The run left the held battle by a reload, so a hold after it waits a full grace period.
    supervisor = Supervisor()
    trip(supervisor, CANNOT_END)
    holding(supervisor, played=1000)
    assert supervisor.climb('stuck', never).kind == RELOAD
    assert (supervisor.hold, supervisor.until) == (None, None)
    assert holding(supervisor, played=1000 + GRACE_FRAMES).kind == HOLD
    assert supervisor.until == 1000 + 2 * GRACE_FRAMES
    supervisor.climb('stuck', never, park=lambda: True, reload_after_park=False)
    assert (supervisor.hold, supervisor.until) == (None, None)


@pytest.mark.parametrize('worker', [Emulator, Gen2Emulator])
def test_frames_a_person_plays_spend_none_of_the_grace_period(worker):
    # The guards stand aside while a person has the game, but its frames still ran the PlayClock, so take
    # control spent the grace period and the hold reloaded as soon as the policy had the game back.
    from pokesim.audio import AudioFeed
    emu = worker.__new__(worker)
    emu.audio, emu._audio_enabled, emu.stopping, emu.speed = AudioFeed(), False, False, 1
    emu.play_clock = PlayClock({'frames': 1000, 'initialized': True})
    emu.frame = emu.executed_frames = 0
    emu.pb, emu._publish_frame, emu._observe, emu._pace = Mock(), Mock(), Mock(), Mock()
    emu.supervisor = Supervisor()
    trip(emu.supervisor, CANNOT_END)
    holding(emu.supervisor, played=1000)
    emu.manual_mode = True
    emu._tick(GRACE_FRAMES)
    assert emu.supervisor.until == 1000 + 2 * GRACE_FRAMES
    assert holding(emu.supervisor, played=emu.play_clock.frames).kind == HOLD
    emu.manual_mode = False
    emu._tick(GRACE_FRAMES)
    assert holding(emu.supervisor, played=emu.play_clock.frames).kind == RELOAD


def test_the_deadline_is_kept_across_a_worker_restart(tmp_path):
    # The deadline lives with the ladder's record, outside any save, so a restart neither moves nor clears it.
    from pokesim.store import Store
    store = Store(tmp_path / 'adventure')
    trip(Supervisor(store), CANNOT_END)
    holding(Supervisor(store), played=1000)
    assert holding(Supervisor(store), played=1000 + GRACE_FRAMES - 1).kind == HOLD
    assert Supervisor(store).until == 1000 + GRACE_FRAMES
    assert holding(Supervisor(store), played=1000 + GRACE_FRAMES).kind == RELOAD
    assert Supervisor(store).until is None and Supervisor(store).reloads == 1


@pytest.mark.parametrize('worker', [Emulator, Gen2Emulator])
def test_an_autosave_in_a_held_battle_keeps_the_play_clock(worker):
    # An autosave in a battle that has run past the timeout writes no save, so the one from before it stays
    # the way out. Gen II skipped the clock too, so a worker restart in a held battle resumed the PlayClock
    # from before the battle, behind the deadline, and the grace period already played was lost.
    kept = {}
    store = SimpleNamespace(get=lambda key, default=None: kept.get(key, default), set=kept.__setitem__,
                            transaction=nullcontext)
    held = SimpleNamespace(
        store=store, play_clock=PlayClock({'frames': 10 ** 6, 'initialized': True}), frame=10 ** 7,
        screen_frame=10 ** 7, battle_frame=0, snapshot=SimpleNamespace(valid=True), steps=Mock(),
        statistics=Mock(), policy=SimpleNamespace(backing_out=False, monitor_tables=Mock()), _write_autosave=Mock())
    worker._autosave(held)
    held._write_autosave.assert_not_called()
    assert PlayClock(kept.get('play_clock')).frames == 10 ** 6


def test_a_hold_kept_from_before_the_deadline_gets_one_at_its_next_guard_trip(tmp_path):
    # A worker upgraded mid-hold reads a record with no deadline. Its next hold starts a full grace period.
    from pokesim.store import Store
    store = Store(tmp_path / 'adventure')
    store.set(KEY, {'reloads': 1, 'exhausted': True, 'battle': [battle()(), False], 'league': [0, 0], 'losses': {}})
    supervisor = Supervisor(store)
    assert (supervisor.until, supervisor.hold) == (None, None)
    rung = holding(supervisor, played=5000)
    assert (rung.kind, rung.first, rung.row) == (HOLD, False, battle()()) and supervisor.until == 5000 + GRACE_FRAMES
    assert holding(Supervisor(store), played=5000 + GRACE_FRAMES).kind == RELOAD


def test_a_replay_without_a_clock_holds_as_before():
    supervisor = Supervisor()
    trip(supervisor, CANNOT_END)
    assert [holding(supervisor).kind for _ in range(3)] == [HOLD] * 3 and supervisor.until is None


def wrote(events):
    """Run each entry's write hook, as the store does in the entry's transaction."""
    for event in events:
        if event.on_write is not None:
            event.on_write()


def test_red_writes_one_journal_row_for_the_battle_it_holds(monkeypatch):
    emu, _, _ = red(monkeypatch, TOWER_4F)
    rows = []
    emu._handle_events = lambda events, snapshot: rows.extend(
        (event.type, event.title, event.body) for event in events) or wrote(events)
    for _ in range(4):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    place = emu.snapshot.map_name
    assert rows == [('stall', HOLD_TITLE, f'Reloading again would only replay the trainer battle at {place}, '
                                          'so the run stays in it and tries again after one game hour.')]
    assert emu.supervisor.hold == {'kind': 'trainer', 'place': place}


def test_red_reloads_once_more_when_the_hold_has_waited_one_game_hour(monkeypatch):
    emu, saves, bundles = red(monkeypatch, TOWER_4F)
    for _ in range(2):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert saves == [False] and emu.supervisor.until == GRACE_FRAMES
    emu.play_clock.frames = GRACE_FRAMES
    Emulator._unstick(emu, 0, NEVER_ENDED)
    # The same reload path to the same save, with the ladder's count unchanged and no second capture.
    assert saves == [False, False] and emu.reloads == 2 and emu.supervisor.reloads == 1
    assert bundles == [('repeat', NEVER_ENDED)] and emu.supervisor.retried


def test_gold_writes_one_journal_row_for_the_battle_it_holds(monkeypatch):
    from test_gen2_park import SAVE as GEN2_SAVE
    from test_gen2_park import hunting
    kept(monkeypatch)
    snapshot = SimpleNamespace(valid=True, started=True, map_name='Route 32', map=0x1A01, in_battle=2, trainer_class=27,
                               enemy_species=92, hall_of_fame_count=0)
    emu, loaded, events = hunting(snapshot=snapshot, stuck_frame=100000, battle_frame=99000)
    emu._event = lambda event, snapshot: events.append(event) or wrote([event])
    emu.policy.hopeless_battle = lambda snapshot: True
    Gen2Emulator._check_guards(emu)
    for _ in range(3):
        emu.frame += 3600
        emu.stuck_frame = emu.battle_frame = emu.frame
        Gen2Emulator._check_guards(emu)
    assert [(event.title, event.body) for event in events if event.type == 'stall'] == [
        (HOLD_TITLE, 'Reloading again would only replay the trainer battle at Route 32, so the run stays in it '
                     'and tries again after one game hour.')]
    # One game hour of played frames later the hold reloads once more, to the same save.
    held = emu.play_clock.frames
    emu.play_clock.frames = held + GRACE_FRAMES
    emu.frame += 3600
    emu.stuck_frame = emu.battle_frame = emu.frame
    Gen2Emulator._check_guards(emu)
    assert loaded == [GEN2_SAVE, GEN2_SAVE] and emu.supervisor.reloads == 1


def failing_once(rows):
    """A journal write that fails the first time, as on a busy database, then keeps each row's title."""
    failures = [sqlite3.OperationalError('database is locked')]

    def write(events):
        if failures:
            raise failures.pop()
        rows.extend(event.title for event in events if event.type == 'stall')
        wrote(events)
    return write


def test_red_a_journal_row_that_failed_to_write_is_written_at_the_next_guard_trip(monkeypatch):
    # The row is all the journal says of a held battle. A failed write marked the battle as having one anyway,
    # so no later trip wrote it. The worker's loop goes on past the error to the next trip.
    emu, _, _ = red(monkeypatch, TOWER_4F)
    rows = []
    write = failing_once(rows)
    emu._handle_events = lambda events, snapshot: write(events)
    Emulator._unstick(emu, 0, NEVER_ENDED)
    with pytest.raises(sqlite3.OperationalError):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    for _ in range(2):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert rows == [HOLD_TITLE]


def test_gold_a_journal_row_that_failed_to_write_is_written_at_the_next_guard_trip(monkeypatch):
    from test_gen2_park import hunting
    kept(monkeypatch)
    snapshot = SimpleNamespace(valid=True, started=True, map_name='Route 32', map=0x1A01, in_battle=2, trainer_class=27,
                               enemy_species=92, hall_of_fame_count=0)
    emu, _, _ = hunting(snapshot=snapshot, stuck_frame=100000, battle_frame=99000)
    emu.policy.hopeless_battle = lambda snapshot: True
    rows = []
    write = failing_once(rows)
    emu._event = lambda event, snapshot: write([event])
    Gen2Emulator._check_guards(emu)
    for trip in range(3):
        emu.frame += 3600
        emu.stuck_frame = emu.battle_frame = emu.frame
        if trip == 0:
            with pytest.raises(sqlite3.OperationalError):
                Gen2Emulator._check_guards(emu)
        else:
            Gen2Emulator._check_guards(emu)
    assert rows == [HOLD_TITLE]


def pushing_fails_once(emu):
    """The push after a journal entry fails the first time, after the entry is in the store."""
    failures = [RuntimeError('push failed')]

    def push(eid, event, shot):
        if failures:
            raise failures.pop()
    emu._push = push


def hold_rows(store):
    return [row['title'] for row in store.events(limit=20) if row['title'] == HOLD_TITLE]


def test_red_a_raise_after_the_hold_row_is_written_writes_no_second_row(monkeypatch, tmp_path):
    # The battle was marked as having its row only after the write returned, and the push and the rest come
    # between. A raise there left it unmarked, so the next trip wrote a second row, and two rows in an hour
    # raise the repeated-stall alert.
    from pokesim.store import Store
    emu, _, _ = red(monkeypatch, TOWER_4F)
    emu.store = Store(tmp_path)
    emu.supervisor = Supervisor(emu.store)
    emu._handle_events = lambda events, snapshot: [emu._journal(event, snapshot, None) for event in events]
    pushing_fails_once(emu)
    Emulator._unstick(emu, 0, NEVER_ENDED)
    with pytest.raises(RuntimeError):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    for _ in range(2):
        Emulator._unstick(emu, 0, NEVER_ENDED)
    assert hold_rows(emu.store) == [HOLD_TITLE]
    # A worker that starts again reads the mark with the row.
    assert Supervisor(emu.store).noted == battle_key(emu.snapshot)


def test_gold_a_raise_after_the_hold_row_is_written_writes_no_second_row(monkeypatch, tmp_path):
    from pokesim.store import Store
    from test_gen2_park import SAVE as GEN2_SAVE
    from test_gen2_park import hunting
    kept(monkeypatch)
    store = Store(tmp_path)
    store.autosaves, store.state_path = lambda: [GEN2_SAVE], lambda name: None
    store.checkpoint_metadata = lambda path: {'frame': 1, 'settled': True}
    snapshot = SimpleNamespace(valid=True, started=True, map_name='Route 32', map=0x1A01, in_battle=2, trainer_class=27,
                               enemy_species=92, hall_of_fame_count=0, playtime=(1, 2, 3), badges=0, owned=set(),
                               seen=set())
    emu, _, _ = hunting(snapshot=snapshot, stuck_frame=100000, battle_frame=99000, store=store,
                        supervisor=Supervisor(store))
    emu.policy.hopeless_battle = lambda snapshot: True
    emu._event = lambda event, snapshot: Gen2Emulator._journal(emu, event, snapshot, None)
    emu._note_achievement = lambda event, eid: Gen2Emulator._note_achievement(emu, event, eid)
    pushing_fails_once(emu)
    Gen2Emulator._check_guards(emu)
    for trip in range(3):
        emu.frame += 3600
        emu.stuck_frame = emu.battle_frame = emu.frame
        if trip == 0:
            with pytest.raises(RuntimeError):
                Gen2Emulator._check_guards(emu)
        else:
            Gen2Emulator._check_guards(emu)
    assert hold_rows(store) == [HOLD_TITLE]
    assert Supervisor(store).noted == battle_key(snapshot)


def test_gold_a_refused_reload_is_not_a_reload_that_changed_nothing(monkeypatch):
    from test_gen2_park import SAVE as GEN2_SAVE
    from test_gen2_park import hunting
    bundles = kept(monkeypatch)
    snapshot = SimpleNamespace(valid=True, started=True, map_name='Route 32', map=0x1A01, in_battle=2, trainer_class=27,
                               enemy_species=92, hall_of_fame_count=0)
    # The only save predates a completed trade the first time, so that reload loads nothing.
    refused = [True]
    emu, loaded, _ = hunting(snapshot=snapshot, stuck_frame=100000, battle_frame=99000,
                             _behind_barrier=lambda metadata: bool(refused) and refused.pop())
    emu.policy.hopeless_battle = lambda snapshot: True
    for _ in range(3):
        emu.frame += 3600
        emu.stuck_frame = emu.battle_frame = emu.frame
        Gen2Emulator._check_guards(emu)
    assert loaded == [GEN2_SAVE] and bundles == [('repeat', CANNOT_END)] and emu.supervisor.stalled
