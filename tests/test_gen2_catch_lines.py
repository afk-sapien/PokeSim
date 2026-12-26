"""Gold, Silver and Crystal log the same two catch lines as Red, Blue and Yellow, through the same watch
(policies/catch_watch.py): a hunt's own target that the PC refuses, and a wild catch target that leaves
the battle uncaught when the bag held balls at its start."""
import logging
from types import SimpleNamespace

import pytest

from battle_fakes import reading
from pokesim import pcvalue
from tests.game_data import gen2_game
from test_gen2_transformed_catch import RAIKOU, meeting, policy_for

PIDGEY, SENTRET = 16, 161
WATCH = 'pokesim.policies.catch_watch'


@pytest.fixture(scope='module')
def data():
    return gen2_game('crystal')


def plain_memory():
    return SimpleNamespace(byte=lambda name: 0, read=lambda name, size: bytes(size))


def wild(data, species, owned, balls, hp=60, in_battle=1):
    snapshot = meeting(data, owned, balls, hp)
    snapshot.enemy_species, snapshot.in_battle = species, in_battle
    return snapshot


def catching(data, balls):
    """A policy in a wild battle with a species the run lacks, after the battle's first decision."""
    policy = policy_for(data)
    policy.capture_move = lambda *args, **kwargs: None
    mem = plain_memory()
    reading(policy, mem)
    policy.battle(wild(data, SENTRET, {RAIKOU}, balls), mem)
    return policy, mem


def test_a_hunt_target_the_pc_refuses_logs_the_class_of_the_refusal_its_species_and_roll_once_a_battle(
        data, monkeypatch, caplog):
    from pokesim.gen2 import postgame, release
    monkeypatch.setattr(postgame, 'running_search', lambda policy: (
        {'species': PIDGEY, 'map': 1, 'method': 'grass'}, {'kind': 'quality', 'species': PIDGEY}))
    monkeypatch.setattr(release, 'catch_worth', lambda *args, **kwargs: pcvalue.Worth(False, pcvalue.SPARE, 0.03125))
    policy = policy_for(data)
    policy.capture_move = lambda *args, **kwargs: None
    snapshot = wild(data, PIDGEY, {RAIKOU, PIDGEY}, [(data.items['ULTRA_BALL'], 20)])
    mem = plain_memory()
    reading(policy, mem)
    with caplog.at_level(logging.INFO, WATCH):
        policy.battle(snapshot, mem)
        # Each later turn of the battle refuses it again and logs nothing.
        policy.battle(snapshot, mem)
    assert [record.getMessage() for record in caplog.records] == [
        f'A wild hunt target was refused: spare, grass DV hunt, {data.species[PIDGEY]["name"]}, roll 0.0312']


def test_a_returned_target_the_pc_refuses_is_counted_until_the_hunt_changes(data, monkeypatch, caplog):
    # Only a hunt's own target logged its refusal, so a returned or requested copy the keep rule refused left
    # no line to read its species and roll from. It is counted under the running hunt, none here, and the
    # count is one line once a hunt starts.
    from pokesim.gen2 import postgame, release
    from pokesim.policies.catch_watch import TALLY_CHECK
    monkeypatch.setattr(release, 'keeps_another', lambda *args, **kwargs: False)
    monkeypatch.setattr(release, 'catch_worth', lambda *args, **kwargs: pcvalue.Worth(False, pcvalue.PUSHES_OUT, 0.5))
    policy = policy_for(data)
    policy.capture_move = lambda *args, **kwargs: None
    policy.returned = {SENTRET}
    snapshot = wild(data, SENTRET, {RAIKOU, SENTRET}, [(data.items['ULTRA_BALL'], 20)])
    mem = plain_memory()
    reading(policy, mem)
    assert policy.running_hunt() is None
    with caplog.at_level(logging.INFO, WATCH):
        policy.battle(snapshot, mem)
        policy.battle(snapshot, mem)
        assert not caplog.records
        monkeypatch.setattr(postgame, 'running_search', lambda policy: (
            {'species': PIDGEY, 'map': 1, 'method': 'grass'}, {'kind': 'quality', 'species': PIDGEY}))
        assert policy.running_hunt() == f'grass DV hunt for {data.species[PIDGEY]["name"]}'
        snapshot.in_battle, snapshot.frame = 0, TALLY_CHECK
        policy.catch_watch.observe(snapshot, mem)
    assert [record.getMessage() for record in caplog.records] == [
        f'Wild foes were refused over a hunt: rarer copy, no hunt, {data.species[SENTRET]["name"]}, count 1, '
        'rolls 0.5 to 0.5']


def test_a_catch_target_that_leaves_uncaught_logs_how_it_ended_and_the_balls_left_by_class(data, caplog):
    ultra, level = data.items['ULTRA_BALL'], data.items['LEVEL_BALL']
    policy, mem = catching(data, [(ultra, 20), (level, 1)])
    # The foe faints at the battle's last step, and the line comes at the first step out of it.
    policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, [(ultra, 19), (level, 1)], hp=0), mem)
    with caplog.at_level(logging.INFO, WATCH):
        line = policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, [(ultra, 19), (level, 1)], in_battle=0), mem)
    assert line == ('A wild catch target left the battle uncaught: fainted, no hunt, 1 balls thrown, '
                    'balls left poke 0, great 0, ultra 19, master 0, apricorn 1')
    assert [record.getMessage() for record in caplog.records] == [line]


def test_a_battle_that_empties_the_bag_logs_every_ball_thrown(data):
    policy, mem = catching(data, [(data.items['ULTRA_BALL'], 20), (data.items['LEVEL_BALL'], 4)])
    policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, []), mem)
    assert policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, [], in_battle=0), mem).endswith(
        'no hunt, 24 balls thrown, balls left poke 0, great 0, ultra 0, master 0, apricorn 0')


def test_a_run_and_the_ball_floor_keep_their_own_end_class(data, monkeypatch):
    from pokesim.gen2 import ledger
    from pokesim.gen2.menus import Flee
    from pokesim.gen2.policy import Policy
    balls = [(data.items['ULTRA_BALL'], 20)]
    policy, mem = catching(data, balls)
    # A run the policy pressed is the battle's last input.
    policy.allowed = lambda task, snapshot: True
    policy.menu_step = lambda snapshot, mem: 'a'
    Policy.battle_task(policy, Flee(), wild(data, SENTRET, {RAIKOU}, balls), mem)
    policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, balls), mem)
    assert ': ran, ' in policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, balls, in_battle=0), mem)
    # The ball floor (planning/throws.py) gives the catch up, and the battle knocks the foe out after it.
    policy, mem = catching(data, balls)
    monkeypatch.setattr(ledger, 'spare_throw', lambda *args: False)
    policy.battle(wild(data, SENTRET, {RAIKOU}, balls), mem)
    policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, balls, hp=0), mem)
    assert ': limit, ' in policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, balls, in_battle=0), mem)


def test_a_shiny_session_names_its_own_hunt_for_a_shiny_foe_only(data, monkeypatch):
    # A shiny session's map row names no species, since any shiny there is its target.
    from pokesim.gen2 import postgame
    monkeypatch.setattr(postgame, 'running_search', lambda policy: (
        {'species': None, 'map': 1, 'method': 'grass'}, {'kind': 'shiny'}))
    balls = [(data.items['ULTRA_BALL'], 20)]
    for shiny, label in ((True, 'grass shiny hunt'), (False, 'no hunt')):
        policy = policy_for(data)
        policy.capture_move = lambda *args, **kwargs: None
        mem = plain_memory()
        reading(policy, mem)
        snapshot = wild(data, SENTRET, {RAIKOU}, balls)
        snapshot.enemy_shiny = shiny
        policy.watch_catch(snapshot, SENTRET, True, False, False)
        assert policy.catch_watch.battle['hunt'] == label


def test_a_blackout_that_shows_only_at_the_first_step_out_logs_nothing(data):
    # The games clear the battle mode before the party's hit points show the blackout (planning/losses.py),
    # so the battle's last step can read a standing party and the step out a fainted one.
    balls = [(data.items['ULTRA_BALL'], 20)]
    policy, mem = catching(data, balls)
    policy.catch_watch.observe(wild(data, SENTRET, {RAIKOU}, balls), mem)
    out = wild(data, SENTRET, {RAIKOU}, balls, in_battle=0)
    out.party = (SimpleNamespace(**{**vars(out.party[0]), 'hp': 0}),)
    assert policy.catch_watch.observe(out, mem) is None
    assert policy.catch_watch.battle is None


def test_a_load_drops_the_battle_being_watched(data):
    from pokesim.gen2.policy import Policy
    policy, mem = catching(data, [(data.items['ULTRA_BALL'], 20)])
    assert policy.catch_watch.battle is not None
    Policy.load_state_dict(policy, {'version': 0})
    assert policy.catch_watch.battle is None
