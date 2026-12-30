"""A stall that goes back to a save ends the turn or sets the visit it was in aside, so the save does not start it again."""
from types import SimpleNamespace

import pytest

from pokesim import config
from pokesim.emulator import Emulator as Gen1
from pokesim.gen2 import standdown
from pokesim.gen2.emulator import Emulator as Gen2
from pokesim.gen2.policy import Goal
from pokesim.gen2.turns import Turns
from pokesim.planning.jobs import MARATHON, SHINY
from pokesim.planning.rotation import EXPLORE, Rotation, Work
from pokesim.play_clock import PlayClock
from pokesim.policies.collection import Collection
from pokesim.runtime.reload import FRAMES_PER_SECOND
from pokesim.runtime.supervision import Supervisor
from test_events import snap
from test_gen2_park import SAVE, STUCK_FRAMES, hunting

SCRIPT = 'TrainerFar'


def quiet(rung, key, collection):
    """A Gold, Silver or Crystal run in ``rung`` that moves but gets nowhere. A load brings its save's collection back."""
    emu, loaded, events = hunting(stuck_frame=100000, progress_frame=100000 - 3 * STUCK_FRAMES - 1)
    policy = emu.policy
    policy.collection, policy.turns = dict(collection), Turns()
    policy.goal = Goal(key, 'A job', 'Route 32', 5, 5)
    policy.picked = (rung, key)

    def load(path):
        loaded.append(path)
        policy.collection = dict(collection)
        policy.turns = Turns(saved)
    saved = Turns().to_dict()
    emu._load_state_file = load
    emu.saves = lambda turns: saved.update(turns.to_dict())
    return emu, loaded, events


def quiet_again(emu, rung, key):
    emu.policy.goal, emu.policy.picked = Goal(key, 'A job', 'Route 32', 5, 5), (rung, key)
    emu.frame += 3 * STUCK_FRAMES + 2
    emu.stuck_frame = emu.frame


def exploring():
    emu, loaded, events = quiet('explore', 'collection_explore', {'explore': ['AWAY', SCRIPT]})
    policy = emu.policy
    policy.turns.begin('explore', Work(EXPLORE, item=(None,)), [])
    policy.ladder_record = 'explore'
    emu.saves(policy.turns)
    policy.turns.rotation.charge(30 * 3600)
    return emu, loaded, events


def test_an_exploring_turn_that_gets_nowhere_ends_and_sets_its_trainer_aside():
    emu, loaded, events = exploring()
    policy = emu.policy
    Gen2._check_guards(emu)
    assert not loaded and [event.title for event in events] == ['Set aside: A job']
    assert standdown.standing_down(policy, standdown.explore_key(SCRIPT))
    assert policy.collection['explore'] is None


def test_the_first_reload_ends_the_turn_the_save_gives_back_and_sets_its_trainer_aside():
    emu, loaded, _ = exploring()
    policy = emu.policy
    # An earlier stall used up the park.
    emu.supervisor.reloads = 1
    Gen2._check_guards(emu)
    assert loaded == [SAVE] and policy.turns.rotation.over
    assert standdown.standing_down(policy, standdown.explore_key(SCRIPT))
    assert not standdown.standing_down(policy, standdown.rung_key('explore'))
    assert policy.collection['explore'] is None


@pytest.mark.parametrize('other', ['request', 'heal'])
def test_a_reload_out_of_other_work_leaves_the_turn_its_time(other):
    emu, loaded, _ = exploring()
    emu.supervisor.reloads = 1
    emu.policy.ladder_record = other
    Gen2._check_guards(emu)
    assert loaded == [SAVE] and not emu.policy.turns.rotation.over


def test_the_first_reload_sets_a_rung_with_no_key_of_its_own_aside():
    emu, loaded, _ = quiet('gifts', 'gift_eevee', {})
    Gen2._check_guards(emu)
    assert loaded == [SAVE]
    assert standdown.standing_down(emu.policy, standdown.rung_key('gifts'))


@pytest.mark.parametrize('rung, key', [('story', 'badge_1'), ('heal', 'heal'), ('funding', 'collection_league'),
                                       ('postgame', 'collection_marathon')])
def test_a_reload_never_sets_the_story_a_heal_a_league_run_or_a_marathon_aside(rung, key):
    emu, loaded, _ = quiet(rung, key, {})
    Gen2._check_guards(emu)
    quiet_again(emu, rung, key)
    Gen2._check_guards(emu)
    assert loaded == [SAVE, SAVE] and not emu.policy.monitor_tables.get('stood_down')


def stuck(project, turns=0, kind=SHINY):
    """The rotation of a Red run after a reload out of a stall in ``project``. The save is ``turns`` turns back."""
    collection = Collection()
    collection.project = project
    collection.rotation.begin(Work(EXPLORE))
    collection.rotation.begin(Work(kind))
    policy, loaded = SimpleNamespace(collection=collection, on_restore=lambda: None), []

    def restore(paths):
        loaded.append(paths[0])
        collection.rotation = Rotation({**collection.rotation.to_dict(), 'turns': collection.rotation.turns - turns})
        return paths[0]
    store = SimpleNamespace(autosaves=lambda: [SAVE], state_path=lambda name: None, get=lambda key: None,
                            checkpoint_metadata=lambda path: {'frame': 1, 'settled': True})
    frame = 100000 + config.STUCK_RELOAD_SECONDS * FRAMES_PER_SECOND
    emu = SimpleNamespace(supervisor=Supervisor(), snapshot=snap(), store=store, frame=frame, reloads=0, input_epoch=0,
                          loop_guard=None, play_clock=PlayClock(), adventure_seed=7, policy=policy, battle_frame=None,
                          throws=None, _behind_barrier=lambda metadata: False, _tick=lambda frames: None,
                          _handle_events=lambda events, snapshot: None, _restore_first_valid=restore,
                          _state_bytes=lambda: b'')
    Gen1._unstick(emu, 100000, 'stuck')
    assert loaded == [SAVE]
    return collection.rotation


TRIP = {'key': 'trainer:12', 'method': 'trainer', 'map': 12, 'fragment': 1, 'flag': 1}


def test_a_red_reload_ends_the_turn_the_save_gives_back_and_no_other():
    assert stuck(TRIP).over and not stuck(TRIP, turns=1).over


def test_a_red_reload_never_ends_a_marathon():
    assert not stuck({'key': 'marathon', 'method': 'marathon'}, kind=MARATHON).over


@pytest.mark.parametrize('project', [TRIP | {'request': 'h'}, {'key': 'rematch', 'method': 'rematch'}, None])
def test_a_red_reload_out_of_a_request_a_league_run_or_the_story_leaves_the_turn_its_time(project):
    assert not stuck(project).over
