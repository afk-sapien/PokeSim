from pathlib import Path
from types import SimpleNamespace

import pytest

from pokesim.play_clock import PlayClock
from pokesim.runtime.emulator import LEAGUE_CHECKPOINT
from pokesim.runtime.supervision import CANNOT_END, HOLD_TITLE, MAX_RELOADS, Supervisor
from pokesim.strategy_data import MAPS

NEVER_ENDED = 'battle never ended'


def step(title):
    """The journal row a stall wrote, by kind: a give-up, a report, or the row for a held battle."""
    return ('give up' if title.startswith('Gave up') else 'report' if title.startswith('Stuck?')
            else 'hold' if title == HOLD_TITLE else title)


def saves(store_path, there=lambda: True):
    """An autosave from part way through the League, and the entry save while ``there``."""
    autosave = SimpleNamespace(name='auto-1.state', stat=lambda: SimpleNamespace(st_mtime=0))
    return SimpleNamespace(autosaves=lambda: [autosave], checkpoint_metadata=lambda path: {'frame': 0, 'settled': True},
                           state_path=lambda name: store_path if name == LEAGUE_CHECKPOINT and there() else None)


def restore(steps, path):
    steps.append('restart' if path.name == LEAGUE_CHECKPOINT else 'reload')
    return path


def red_league(why=NEVER_ENDED, project=True, wins=1, championships=None, win_before=None, stalls=MAX_RELOADS + 2,
               same=False, entry=lambda stall: 'ok', supervisor=None, played=0):
    """The stalls of a Red run that loses the same League attempt. ``wins`` is the cartridge's Hall of Fame
    count and ``championships`` the run's own, the same by default. The run wins once more before stall
    number ``win_before``. ``same`` meets the same foe at each stall. ``entry`` gives the entry save at each
    stall: 'ok', 'absent', or 'fails' to load. ``played`` is the PlayClock's frames."""
    from pokesim.emulator import Emulator
    from pokesim.events import RunMemory
    steps, abandoned, at = [], [], [0]

    def first_valid(candidates):
        return restore(steps, next(path for path in candidates
                                   if path.name != LEAGUE_CHECKPOINT or entry(at[0]) != 'fails'))
    collection = SimpleNamespace(project={'method': 'league'} if project else None, abandon=abandoned.append)
    policy = SimpleNamespace(collection=collection, goal=SimpleNamespace(title='Challenge Agatha'), on_restore=lambda: None)
    emu = SimpleNamespace(policy=policy, supervisor=supervisor or Supervisor(), reloads=0, input_epoch=0, loop_guard=None,
                          frame=10 ** 6, play_clock=PlayClock({'frames': played}), adventure_seed=7,
                          store=saves(Path(LEAGUE_CHECKPOINT), there=lambda: entry(at[0]) != 'absent'),
                          snapshot=SimpleNamespace(started=True, valid=True, map_name="Agatha's Room", map=MAPS['AGATHAS_ROOM'],
                                                   in_battle=2, trainer_class=1, hall_of_fame_count=wins),
                          mem=RunMemory(championships=wins if championships is None else championships),
                          _restore_first_valid=first_valid, _tick=lambda frames: None,
                          _behind_barrier=lambda metadata: False, _state_bytes=lambda: b'',
                          _handle_events=lambda events, snap: steps.extend(step(event.title) for event in events))
    for stall in range(stalls):
        at[0] = stall
        emu.mem.championships += stall == win_before
        emu.snapshot.trainer_class = 1 if same else 1 + stall
        Emulator._unstick(emu, emu.frame, why)
        if 'give up' in steps or emu.supervisor.exhausted:
            break
    return steps, emu.supervisor, abandoned


def crystal_league(why=NEVER_ENDED, same=False, held='league_loop', entry=lambda stall: 'ok'):
    """The stalls of a Crystal run that loses the same postgame League run. ``held`` is the run's held goal, a
    repeat run (``league_loop``) or a run for prize money (``funding``). The rest is as in red_league."""
    from pokesim.gen2.emulator import Emulator
    steps, at = [], [0]
    run = SimpleNamespace(recoveries=0, menu=None, collection={held: 2}, goal=None, decisions=0,
                          in_league=lambda snapshot: True)

    def load(path):
        if path.name == LEAGUE_CHECKPOINT and entry(at[0]) == 'fails':
            raise OSError('the entry save could not be read')
        restore(steps, path)
        # Each reload restores the save's policy, which forgets the attempt.
        run.collection.clear()
        run.collection.update({held: 2})

    emu = SimpleNamespace(supervisor=Supervisor(), store=saves(Path(LEAGUE_CHECKPOINT), there=lambda: entry(at[0]) != 'absent'),
                          frame=100000, reloads=0, last_reload=0,
                          play_clock=PlayClock(), adventure_seed=7, policy=run, _load_state_file=load,
                          _state_bytes=lambda: b'', _clock_reading=lambda: None,
                          snapshot=SimpleNamespace(valid=True, started=True, map_name="Koga's Room", map=0x0B03,
                                                   in_battle=2, trainer_class=1, hall_of_fame_count=1),
                          _behind_barrier=lambda metadata: False, _tick=lambda frames: None, _reset_watch=lambda: None,
                          _event=lambda event, snapshot: steps.append(step(event.title)))
    for stall in range(MAX_RELOADS):
        at[0] = stall
        emu.snapshot.trainer_class = 1 if same else 1 + stall
        Emulator._unstick(emu, 100000, why)
        if run.collection.get('league_entered'):
            steps.append('called off')
            break
        if emu.supervisor.exhausted:
            break
    return steps, emu.supervisor


def test_a_red_league_attempt_restarted_again_and_again_is_called_off_before_the_report():
    steps, supervisor, abandoned = red_league()
    assert steps == ['reload', 'restart', 'give up']
    assert abandoned == ['Battle never ended and 2 reloads did not help']
    assert (supervisor.reloads, supervisor.stalled, supervisor.league) == (0, False, (1, 0))


def test_a_battle_that_cannot_end_is_called_off_at_its_third_restart():
    steps, supervisor, _ = red_league(CANNOT_END)
    assert steps == ['restart', 'restart', 'give up'] and not supervisor.stalled


def test_a_red_league_win_past_the_cartridge_cap_starts_the_restart_count_again():
    # pokered stops counting Hall of Fame entries at 255, so only the run's own count shows a win there.
    assert red_league(CANNOT_END, wins=255, championships=255, win_before=1, stalls=2)[1].league == (256, 1)
    assert red_league(CANNOT_END, wins=255, championships=8805, win_before=1, stalls=2)[1].league == (8806, 1)
    # A run count below the cartridge's, as in an old save, reads the cartridge's.
    assert red_league(CANNOT_END, wins=255, championships=3, win_before=1, stalls=2)[1].league == (255, 2)


def test_a_first_league_run_has_nothing_to_call_off_and_reports_as_before():
    steps, supervisor, abandoned = red_league(project=False, wins=0)
    assert steps[:4] == ['reload', 'restart', 'restart', 'report']
    assert steps.count('reload') + steps.count('restart') == MAX_RELOADS
    assert supervisor.exhausted and not abandoned


def test_the_same_league_battle_tries_each_save_once_then_ends_the_stretch():
    # A recent save and then the entry save are tried once each. A first League run has nothing to give up, so
    # it holds.
    steps, supervisor, abandoned = red_league(same=True)
    assert steps == ['reload', 'restart', 'give up'] and len(abandoned) == 1 and not supervisor.stalled
    steps, supervisor, abandoned = red_league(project=False, wins=0, same=True)
    assert steps == ['reload', 'restart', 'hold'] and supervisor.exhausted and not abandoned


@pytest.mark.parametrize('why', [NEVER_ENDED, CANNOT_END])
def test_both_generations_call_the_league_off_on_the_same_stall_without_a_report(why):
    red, _, _ = red_league(why)
    crystal, supervisor = crystal_league(why)
    # The Gen II entry save is at the Indigo Plateau Pokémon Center, outside the League, so Crystal
    # restarts there and then leaves to prepare. Red's is inside, so it gives up where it stands.
    assert crystal[:-1] == red[:-1] + ['restart'] and crystal[-1] == 'called off'
    assert 'report' not in crystal and not supervisor.stalled


@pytest.mark.parametrize('held', ['league_loop', 'funding'])
@pytest.mark.parametrize('why', [NEVER_ENDED, CANNOT_END])
def test_a_crystal_league_run_that_meets_the_same_battle_still_reaches_its_entry_save_and_call_off(why, held):
    steps, supervisor = crystal_league(why, same=True, held=held)
    first = ['restart'] if why == CANNOT_END else ['reload', 'restart']
    assert steps == first + ['restart', 'called off'] and not supervisor.stalled
    # A first League run has nothing to call off, so it holds.
    steps, supervisor = crystal_league(why, same=True, held='story')
    assert steps == first + ['hold'] and supervisor.exhausted
