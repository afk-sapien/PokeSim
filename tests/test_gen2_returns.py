"""Walking returns for Gen II's one-time legendary and overworld encounters."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from battle_fakes import fight


class Banked:
    def __init__(self):
        self.raw = bytearray(65536)

    def __getitem__(self, key):
        return self.raw[key[1] if isinstance(key, tuple) else key]

    def __setitem__(self, key, value):
        self.raw[key[1] if isinstance(key, tuple) else key] = value


class Scene(SimpleNamespace):
    """A snapshot whose event flags are the ones the world's memory holds now."""
    @property
    def event_flags(self):
        _, base = self.data.symbols['wEventFlags']
        return bytes(self.memory.raw[base:base + 256])  # the length pokecore reads


class World:
    """A cartridge RAM image with only what the walking returns read."""
    def __init__(self, data, store):
        self.data, self.store, self.memory = data, store, Banked()
        self.snapshot = Scene(data=data, memory=self.memory, frame=0, valid=True, started=True, in_battle=False,
                              map=data.map_ids['NEW_BARK_TOWN'], owned=set(), tiles=('',) * 18, party=(), stored=(),
                              hall_of_fame_count=1, items=(), roamers=(), event=self.event)

    def flag(self, name, value=True):
        from pokesim.gen2.returns import write_flag
        write_flag(self.memory, self.data, name, value)

    def event(self, name):
        _, base = self.data.symbols['wEventFlags']
        index = self.data.events[name]
        return bool(self.memory.raw[base + index // 8] & 1 << index % 8)

    def byte(self, name, offset=0):
        return self.memory.raw[self.data.symbols[name][1] + offset]

    def walk(self, total):
        self.store.set('cartridge-steps-v1', {'total': total, 'available': True})


@pytest.fixture
def world(data, tmp_path, monkeypatch):
    from pokesim import config
    from pokesim.store import Store
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 100)
    monkeypatch.setattr(config, 'EVENT_RETURN_STEPS', 50)
    monkeypatch.setattr(config, 'CELEBI_EVENT', False, raising=False)
    store = Store(tmp_path)
    try:
        yield World(data, store)
    finally:
        store.close()


def capture(store, dex):
    from pokesim.gen2.returns import consume
    with store.lock, store.db:
        consume(store.db, dex)


def test_lugia_returns_only_away_from_its_chamber_and_stays_closed_after_capture(world):
    from pokesim import return_claims
    from pokesim.gen2.returns import KEY, claims, observe
    from pokesim.state import claims as ledger
    data, snap = world.data, world.snapshot
    for flag in ('EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA'):
        world.flag(flag)
    snap.owned = {249}
    world.walk(99)
    assert observe(world.store, snap, world.memory) == ([], False)
    world.walk(100)
    snap.map = data.map_ids['WHIRL_ISLAND_LUGIA_CHAMBER']
    events, changed = observe(world.store, snap, world.memory)
    assert (events, changed) == ([], False) and world.event('EVENT_FOUGHT_LUGIA')
    assert return_claims.rows(world.store.db)[249]['state'] == ledger.OPEN
    snap.map = data.map_ids['OLIVINE_CITY']
    events, changed = observe(world.store, snap, world.memory)
    assert changed and [event.title for event in events] == ['Lugia has returned!']
    assert not world.event('EVENT_FOUGHT_LUGIA') and not world.event('EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA')
    assert claims(world.store) == ({249}, set())
    capture(world.store, 249)
    assert claims(world.store) == (set(), {249})
    # Restoring a checkpoint taken while the claim was open cannot bring Lugia back.
    observe(world.store, snap, world.memory)
    assert world.event('EVENT_FOUGHT_LUGIA') and world.event('EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA')
    world.walk(250)
    observe(world.store, snap, world.memory)
    assert claims(world.store) == ({249}, set()) and world.store.get(KEY)['cycle'] == 2


def test_a_refused_lugia_return_closes_until_the_next_milestone(world, monkeypatch):
    from pokesim.gen2 import release
    from pokesim.gen2.legendary import Recovery
    from pokesim.gen2.policy import Goal, Policy
    from pokesim.gen2.quests import legends
    from pokesim.gen2.returns import claims, decline, observe
    data, snap = world.data, world.snapshot
    for flag in ('EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA'):
        world.flag(flag)
    snap.owned, snap.map = {249}, data.map_ids['OLIVINE_CITY']
    world.walk(100)
    observe(world.store, snap, world.memory)
    ready, closed = claims(world.store)
    policy = Policy(data)
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key())
    policy.needed_move = lambda snapshot: 0
    policy.capture_move = lambda *args: None
    policy.remedy = lambda *args, **kwargs: False
    policy.returned = set(ready)
    # The PC already holds a better Lugia, so the battle refuses the catch.
    monkeypatch.setattr(release, 'keeps_another', lambda *args, **kwargs: False)
    battle = SimpleNamespace(party=(), stored=(), text='FIGHT', tiles=(), map=data.map_ids['WHIRL_ISLAND_LUGIA_CHAMBER'],
        in_battle=1, enemy_species=249, enemy_level=40, enemy_hp=150, owned={249}, can_catch=True, badges=65535,
        money=10000, pockets={'balls': [(data.items['ULTRA_BALL'], 20)]})
    mem = SimpleNamespace(byte=lambda name: 0, read=lambda name, size: b'\xff' * size)
    assert fight(policy, battle, mem).button != ('Throw', data.items['ULTRA_BALL'])
    assert policy.declined == {249} and 249 not in policy.returned
    for dex in policy.declined:
        decline(world.store, dex)
    ready, closed = claims(world.store)
    assert (ready, closed) == (set(), {249})
    flags = {'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_RELEASED_THE_BEASTS', 'EVENT_FOUGHT_HO_OH', 'EVENT_FOUGHT_SUICUNE'}
    wing = data.items['RAINBOW_WING' if data.game == 'silver' else 'SILVER_WING']
    plan = SimpleNamespace(owned={243, 244, 245, 249, 250, 251}, can_catch=True, items=((wing, 1),),
                           event=lambda name: name in flags, roamers=(), map=data.map_ids['NEW_BARK_TOWN'],
                           party=[], stored=[], pockets={'balls': [(data.items['ULTRA_BALL'], 20)]})
    planner = SimpleNamespace(data=data, collection={}, returned={249},
                              person=lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0))
    assert legends(planner, plan, Goal, returned={249}).key == 'legend_lugia'
    planner.returned = ready
    assert legends(planner, plan, Goal, returned=ready) is None
    # The declined encounter is hidden again, and the #217 retry timers leave it hidden however long the wait.
    observe(world.store, snap, world.memory)
    assert world.event('EVENT_FOUGHT_LUGIA') and world.event('EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA')
    recovery = Recovery({'pending': {'249': 0}, 'attempts': {'249': 1}})
    for frame in range(0, 120 * 2000, 120):
        snap.frame = frame
        assert recovery.observe(snap, world.memory, frame, repeat=ready, blocked=closed) == []
    assert world.event('EVENT_FOUGHT_LUGIA')
    world.walk(200)
    observe(world.store, snap, world.memory)
    assert claims(world.store) == ({249}, set())


def test_caught_roaming_beasts_restart_at_their_native_routes(world):
    from pokesim.gen2.returns import ROAMERS, claims, observe
    data, snap = world.data, world.snapshot
    beasts = [243, 244] + ([245] if data.game != 'crystal' else [])
    world.flag('EVENT_RELEASED_THE_BEASTS')
    for dex in beasts:
        base = data.symbols[f'wRoamMon{ROAMERS[dex][0]}'][1]
        world.memory.raw[base:base + 5] = bytes((0, 40, 0xFF, 0xFF, 0))
    snap.owned = set(beasts)
    world.walk(100)
    events, changed = observe(world.store, snap, world.memory)
    assert changed and len(events) == len(beasts)
    for dex in beasts:
        slot, start = ROAMERS[dex]
        mid = data.map_ids[start]
        assert world.memory.raw[data.symbols[f'wRoamMon{slot}'][1]:][:5] == bytes((dex, 40, mid >> 8, mid & 0xFF, 0))
    assert claims(world.store)[0] == set(beasts)
    capture(world.store, 243)
    observe(world.store, snap, world.memory)
    assert world.byte('wRoamMon1') == 0 and world.byte('wRoamMon1', 2) == 0xFF
    assert world.byte('wRoamMon2') == 244


def test_crystal_suicune_reopens_its_tin_tower_scene(world):
    from pokesim.gen2.returns import observe
    data, snap = world.data, world.snapshot
    if data.game != 'crystal':
        pytest.skip('Suicune waits in the Tin Tower only in Crystal')
    for flag in ('EVENT_FOUGHT_SUICUNE', 'EVENT_TIN_TOWER_1F_SUICUNE'):
        world.flag(flag)
    world.memory.raw[data.symbols['wTinTower1FSceneID'][1]] = 1
    snap.owned = {245}
    world.walk(100)
    observe(world.store, snap, world.memory)
    assert not world.event('EVENT_FOUGHT_SUICUNE') and world.byte('wTinTower1FSceneID') == 0


def test_celebi_returns_only_with_the_custom_gs_ball_event(world, monkeypatch):
    from pokesim import config
    from pokesim.gen2.returns import claims, observe
    data, snap = world.data, world.snapshot
    if data.game != 'crystal':
        pytest.skip('The GS Ball quest is Crystal only')
    for flag in ('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER', 'EVENT_GAVE_GS_BALL_TO_KURT'):
        world.flag(flag)
    snap.owned = {251}
    world.walk(100)
    observe(world.store, snap, world.memory)
    assert claims(world.store)[0] == set()
    monkeypatch.setattr(config, 'CELEBI_EVENT', True, raising=False)
    world.walk(200)
    observe(world.store, snap, world.memory)
    assert world.event('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER'), 'needs the distributed GS Ball'
    world.memory.raw[data.symbols['sGSBallFlag'][1]] = 0x0b
    events, _ = observe(world.store, snap, world.memory)
    assert [event.title for event in events] == ['Celebi has returned!']
    assert not world.event('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER')
    assert not world.event('EVENT_GAVE_GS_BALL_TO_KURT')
    # The shrine battle ended without a capture, so the GS Ball quest opens again.
    for flag in ('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER', 'EVENT_GAVE_GS_BALL_TO_KURT'):
        world.flag(flag)
    observe(world.store, snap, world.memory)
    assert not world.event('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER')


def test_recovery_repeats_returned_legendaries_and_rearms_missed_roamers(world):
    from pokesim.gen2.legendary import Recovery
    from pokesim.gen2.returns import ROAMERS
    data, snap = world.data, world.snapshot
    world.flag('EVENT_FOUGHT_HO_OH')
    world.flag('EVENT_TIN_TOWER_ROOF_HO_OH')
    snap.owned = {250}
    recovery = Recovery({'pending': {'250': 0}, 'attempts': {'250': 1}})
    assert recovery.observe(snap, world.memory, 0) == []
    assert recovery.observe(snap, world.memory, 0, repeat={250}, blocked={250}) == []
    recovery.pending['250'] = 0
    assert recovery.observe(snap, world.memory, 0, repeat={250}) == [250]
    assert not world.event('EVENT_FOUGHT_HO_OH')
    world.flag('EVENT_RELEASED_THE_BEASTS')
    recovery = Recovery({'pending': {'244': 0}, 'attempts': {'244': 1}})
    snap.roamers = ({'species': 243, 'map': data.map_ids['ROUTE_42']},)
    assert recovery.observe(snap, world.memory, 0) == [244]
    mid = data.map_ids[ROAMERS[244][1]]
    assert world.memory.raw[data.symbols['wRoamMon2'][1]:][:5] == bytes((244, 40, mid >> 8, mid & 0xFF, 0))


@pytest.mark.parametrize('misses', [1, 5, 6])
def test_recovery_waits_as_before_and_reads_older_saves(world, misses):
    from pokesim.gen2.legendary import Recovery
    world.flag('EVENT_FOUGHT_HO_OH')
    snap = world.snapshot
    saved = {'pending': {}, 'attempts': {'250': misses - 1}}
    recovery = Recovery(saved)
    assert recovery.state_dict() == saved
    wait = min(180000, 36000 * misses)
    recovery.observe(snap, world.memory, 1000)
    assert recovery.pending == {'250': 1000 + wait}
    assert recovery.attempts == {'250': misses}
    # The wait ends at a PlayClock frame, so a reload keeps it as it was.
    restored = Recovery(recovery.state_dict())
    assert restored.observe(snap, world.memory, 1000 + wait - 1) == []
    assert restored.pending == {'250': 1000 + wait}


def test_recovery_moves_an_older_wait_onto_the_play_clock(world):
    # An older checkpoint kept the frames each wait had left, and counted them only outside battle.
    from pokesim.gen2.legendary import Recovery
    world.flag('EVENT_FOUGHT_HO_OH')
    snap = world.snapshot
    saved = {'pending': {'250': 5000}, 'attempts': {'250': 2}}
    recovery = Recovery(saved)
    assert recovery.state_dict() == saved
    snap.in_battle = True
    recovery.observe(snap, world.memory, 90000)
    snap.in_battle = False
    recovery.observe(snap, world.memory, 90120)
    assert recovery.state_dict() == {'pending': {'250': 95000}, 'attempts': {'250': 2}, 'clock': 'play'}
    assert Recovery(recovery.state_dict()).pending == {'250': 95000}


def test_recovery_restarts_the_gs_ball_quest_after_a_first_celebi_miss(world, monkeypatch):
    from pokesim import config
    from pokesim.gen2.legendary import Recovery
    data, snap = world.data, world.snapshot
    if data.game != 'crystal':
        pytest.skip('The GS Ball quest is Crystal only')
    for flag in ('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER', 'EVENT_GAVE_GS_BALL_TO_KURT'):
        world.flag(flag)
    recovery = Recovery({'pending': {'251': 0}, 'attempts': {'251': 1}})
    # Without the custom GS Ball event there is no quest to restart.
    assert recovery.observe(snap, world.memory, 0) == []
    monkeypatch.setattr(config, 'CELEBI_EVENT', True, raising=False)
    world.memory.raw[data.symbols['sGSBallFlag'][1]] = 0x0b
    snap.map = data.map_ids['ILEX_FOREST']
    assert recovery.observe(snap, world.memory, 0) == []
    snap.map = data.map_ids['ROUTE_34']
    assert recovery.observe(snap, world.memory, 0) == [251]
    assert not world.event('EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER')
    assert not world.event('EVENT_GAVE_GS_BALL_TO_KURT')
    # A quest still in progress is left alone.
    recovery = Recovery({'pending': {'251': 0}, 'attempts': {'251': 1}})
    assert recovery.observe(snap, world.memory, 0) == [] and '251' not in recovery.pending


def test_a_headless_run_reopens_returns_and_retries_from_its_own_store(world):
    from pokesim.gen2 import store_observe
    from pokesim.gen2.legendary import Recovery
    snap = world.snapshot
    for flag in ('EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA'):
        world.flag(flag)
    snap.owned = {249}
    # An application save counted Ho-Oh's wait on its PlayClock with 30000 frames of it left.
    saved = {'pending': {'250': 50000}, 'attempts': {'250': 1}, 'clock': Recovery.CLOCK}
    retries = Recovery.loaded({'legendary_recovery': saved, 'play_clock': {'frames': 20000}}, 7)
    assert retries.pending == {'250': 30007}
    policy = SimpleNamespace(declined=set())
    run = SimpleNamespace(store=world.store, policy=policy, pb=SimpleNamespace(memory=world.memory), data=world.data,
                          steps=SimpleNamespace(value={'total': 0, 'available': True}), legendary_recovery=retries)
    world.walk(0)
    assert store_observe.observe(run, snap, 7) == ([], False)
    # The walked steps the run's store keeps bring Lugia back, as an adventure's do.
    run.steps.value['total'] = 100
    events, changed = store_observe.observe(run, snap, 7)
    assert changed and [event.title for event in events] == ['Lugia has returned!']
    assert 249 in policy.returned and not world.event('EVENT_FOUGHT_LUGIA')


def test_a_scenario_return_survives_the_store_observe_and_a_reload(world):
    """A replay's returned edit set the policy's returns, and the next store observe read them back from the
    run's empty claims ledger, so a Silver replay never offered the trips back its adventure had. The edit
    opens the claims in the run's own ledger, which delivers them as an adventure's does, and a reload to the
    checkpoint opens them again."""
    from pokesim.gen2 import store_observe
    from pokesim.gen2.legendary import Recovery
    from pokesim.scenarios import apply_gen2_edits
    snap, flags = world.snapshot, ('EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA')
    for flag in flags:
        world.flag(flag)
    snap.owned = {249}
    policy = SimpleNamespace(declined=set())
    run = SimpleNamespace(store=world.store, policy=policy, pb=SimpleNamespace(memory=world.memory), data=world.data,
                          steps=SimpleNamespace(value={'total': 0, 'available': True}),
                          legendary_recovery=Recovery.loaded({}, 0))
    world.walk(0)
    apply_gen2_edits(run, {'returned': [249]})
    store_observe.observe(run, snap, 7)
    assert 249 in policy.returned and not world.event('EVENT_FOUGHT_LUGIA')
    # Caught, then a reload to the checkpoint, where the encounter is spent again.
    capture(world.store, 249)
    store_observe.observe(run, snap, 8)
    assert 249 not in policy.returned
    for flag in flags:
        world.flag(flag)
    apply_gen2_edits(run, {'returned': [249]}, reload=True)
    store_observe.observe(run, snap, 9)
    assert 249 in policy.returned and not world.event('EVENT_FOUGHT_LUGIA')


@pytest.fixture
def looks(world, monkeypatch):
    """A run over ``world`` past its first looks, and the times the returns ran since. Walking brings the
    fought Sudowoodo back at step 50 and Lugia at step 100."""
    from pokesim import config
    from pokesim.gen2 import release, returns, store_observe
    from pokesim.gen2.legendary import Recovery
    monkeypatch.setattr(config, 'CELEBI_EVENT', True, raising=False)
    monkeypatch.setattr(release, 'keeps_another', lambda *args, **kwargs: True)
    snap = world.snapshot
    for flag in ('EVENT_FOUGHT_SUDOWOODO', 'EVENT_ROUTE_36_SUDOWOODO',
                 'EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA'):
        world.flag(flag)
    snap.owned = {249}
    run = SimpleNamespace(store=world.store, policy=SimpleNamespace(declined=set()), data=world.data,
                          pb=SimpleNamespace(memory=world.memory),
                          steps=SimpleNamespace(value={'total': 0, 'available': True}),
                          legendary_recovery=Recovery.loaded({}, 0))
    for _ in range(2):
        store_observe.observe(run, snap, 0)
    ran, observe = [], returns.observe_events

    def counted(*args):
        ran.append(args)
        return observe(*args)
    monkeypatch.setattr(returns, 'observe_events', counted)
    return run, ran


def test_a_look_at_nothing_new_leaves_the_returns_alone(world, looks, monkeypatch):
    from pokesim.gen2 import store_observe
    run, ran = looks
    monkeypatch.setattr(world.store, 'transaction', lambda: pytest.fail('a look at nothing new opened a transaction'))
    for now in range(3):
        world.snapshot.frame = now
        run.steps.value['total'] += 1
        assert store_observe.observe(run, world.snapshot, now) == ([], False)
    assert not ran


def test_the_step_that_brings_a_return_due_runs_the_returns_again(world, looks):
    from pokesim.gen2 import store_observe
    run, ran = looks
    run.steps.value['total'] = 49
    assert store_observe.observe(run, world.snapshot, 0) == ([], False) and not ran
    run.steps.value['total'] = 50
    events, changed = store_observe.observe(run, world.snapshot, 0)
    assert changed and [event.title for event in events] == ['Sudowoodo has returned!'] and len(ran) == 1
    store_observe.observe(run, world.snapshot, 0)
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 2
    # Sudowoodo is out and its clock stays due, so Lugia's step is the next one that matters.
    run.steps.value['total'] = 99
    assert store_observe.observe(run, world.snapshot, 0) == ([], False) and len(ran) == 2
    run.steps.value['total'] = 100
    events, changed = store_observe.observe(run, world.snapshot, 0)
    assert changed and [event.title for event in events] == ['Lugia has returned!'] and len(ran) == 3


def test_a_step_count_taken_back_runs_the_returns_again(world, looks):
    """A load can put back a count below the one the returns settled at, where an earlier clock is not yet due."""
    from pokesim.gen2 import store_observe
    run, ran = looks
    run.steps.value['total'] = -1
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 1


@pytest.mark.parametrize('change', [
    dict(valid=False), dict(started=False), dict(in_battle=True), dict(tiles=('┌',) * 18), dict(map=0),
    dict(hall_of_fame_count=2), dict(items=((1, 1),)),
    dict(party=(SimpleNamespace(species=133),)), dict(stored=(SimpleNamespace(species=133),))],
    ids=lambda change: next(iter(change)))
def test_a_changed_input_runs_the_returns_again(world, looks, change):
    from pokesim.gen2 import store_observe
    run, ran = looks
    assert getattr(world.snapshot, next(iter(change))) != next(iter(change.values()))
    vars(world.snapshot).update(change)
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 1


@pytest.mark.parametrize('name, offset', [
    ('wEventFlags', 0), ('wScriptRunning', 0), ('wTradeFlags', 0), ('wVariableSprites', 4), ('sGSBallFlag', 0),
    ('wRoamMon1', 0), ('wRoamMon2', 0)])
def test_a_changed_cartridge_byte_runs_the_returns_again(world, looks, name, offset):
    from pokesim.gen2 import store_observe
    run, ran = looks
    if name not in world.data.symbols:
        assert world.data.game != 'crystal' and name == 'sGSBallFlag'
        return
    world.memory.raw[world.data.symbols[name][1] + offset] ^= 1
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 1


@pytest.mark.parametrize('flag', [
    'EVENT_ROUTE_36_SUDOWOODO', 'EVENT_VERMILION_CITY_SNORLAX', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA',
    'EVENT_TIN_TOWER_ROOF_HO_OH'])
def test_a_changed_room_flag_runs_the_returns_again(world, looks, flag):
    """These flags sit near the end of the event region."""
    from pokesim.gen2 import store_observe
    run, ran = looks
    world.flag(flag, not world.event(flag))
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 1


def test_walking_steps_that_cannot_be_read_run_the_returns_again(world, looks):
    from pokesim.gen2 import store_observe
    run, ran = looks
    run.steps.value['available'] = False
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 1


def test_the_walk_to_the_edge_of_route_37_runs_the_returns_again(world, looks):
    """On one map only the height tells whether the next load needs the twins' sprite or the returned
    Sudowoodo's."""
    from pokesim.gen2 import store_observe
    (run, ran), snap = looks, world.snapshot
    run.steps.value['total'] = 50
    snap.map, snap.y = world.data.map_ids['ROUTE_37'], 6
    for _ in range(3):
        store_observe.observe(run, snap, 0)
    assert not world.event('EVENT_ROUTE_36_SUDOWOODO') and world.byte('wVariableSprites', 4) == 0x26
    ran.clear()
    store_observe.observe(run, snap, 0)
    assert not ran
    snap.y = 15
    store_observe.observe(run, snap, 0)
    assert len(ran) == 1 and world.byte('wVariableSprites', 4) == 0x52


def test_a_roaming_beast_on_the_move_leaves_the_returns_alone(world, looks):
    from pokesim.gen2 import store_observe
    run, ran = looks
    world.memory.raw[world.data.symbols['wRoamMon1'][1] + 3] ^= 1
    store_observe.observe(run, world.snapshot, 0)
    assert not ran


def test_a_write_from_either_side_runs_the_returns_again(world, looks, tmp_path):
    from pokesim.gen2 import store_observe
    from pokesim.store import Store
    run, ran = looks
    world.store.set('anything', 1)
    for _ in range(2):
        store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 1
    other = Store(tmp_path)
    try:
        other.set('anything', 2)
    finally:
        other.close()
    store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 2


def test_another_store_runs_the_returns_again(world, looks, tmp_path):
    """A restart opens a new store, whose write count can equal the old one's."""
    from pokesim.gen2 import store_observe
    from pokesim.store import Store
    run, ran = looks
    run.store = Store(tmp_path / 'other')  # on the same file, opening it would move the first one's count
    try:
        run.store.epoch = world.store.epoch
        store_observe.observe(run, world.snapshot, 0)
    finally:
        run.store.close()
    assert len(ran) == 1


def test_a_look_that_changed_the_cartridge_is_followed_by_another(world, looks, monkeypatch):
    from pokesim.gen2 import returns, store_observe
    run, _ = looks
    ran = []

    def changed(*args):
        ran.append(args)
        return [], True
    monkeypatch.setattr(returns, 'observe_events', changed)
    world.snapshot.hall_of_fame_count = 2
    for _ in range(2):
        store_observe.observe(run, world.snapshot, 0)
    assert len(ran) == 2


def test_a_reload_does_not_repeat_return_or_retry_notices(world):
    from pokesim.gen2.legendary import Recovery, first_notice
    from pokesim.gen2.returns import observe
    snap = world.snapshot
    flags = ('EVENT_FOUGHT_LUGIA', 'EVENT_WHIRL_ISLAND_LUGIA_CHAMBER_LUGIA')
    for flag in flags:
        world.flag(flag)
    snap.owned = {249}
    world.walk(100)
    assert [event.title for event in observe(world.store, snap, world.memory)[0]] == ['Lugia has returned!']
    # A stuck-recovery reload restores RAM from before the return; the claim is already announced.
    saved = bytes(world.memory.raw)
    for flag in flags:
        world.flag(flag)
    assert observe(world.store, snap, world.memory)[0] == []
    world.memory.raw[:] = saved
    # The restored checkpoint carries the Recovery state from before its retry, so the same retry runs again.
    state = {'pending': {'249': 0}, 'attempts': {'249': 1}}
    for _ in range(2):
        for flag in flags:
            world.flag(flag)
        assert Recovery(state).observe(snap, world.memory, 0, repeat={249}) == [249]
    assert first_notice(world.store, 249, 1) and not first_notice(world.store, 249, 1)
    assert first_notice(world.store, 249, 2)


@pytest.mark.parametrize('key, dex, flags', [
    ('sudowoodo', 185, ('EVENT_FOUGHT_SUDOWOODO', 'EVENT_ROUTE_36_SUDOWOODO')),
    ('snorlax', 143, ('EVENT_FOUGHT_SNORLAX', 'EVENT_VERMILION_CITY_SNORLAX'))])
def test_overworld_statics_return_after_walking_until_caught(world, key, dex, flags):
    from pokesim.gen2.returns import EVENTS, event_status, observe_events, returned_events
    snap = world.snapshot
    for flag in flags:
        world.flag(flag)
    world.walk(10)
    assert observe_events(world.store, snap, world.memory) == ([], False)
    assert world.store.get(EVENTS)['clocks'][key]['next_at'] == 60
    world.walk(60)
    events, changed = observe_events(world.store, snap, world.memory)
    assert changed and events[0].type == 'event_return' and events[0].title.endswith('has returned!')
    # Only the object comes back. The fought flag also opens the Victory Road Gate, so it stays set.
    assert world.event(flags[0]) and not world.event(flags[1]) and returned_events(world.store) == {dex}
    if key == 'sudowoodo':
        assert world.byte('wVariableSprites', 4) == 0x52
    assert event_status(world.store)['activities'][0]['ready']
    # A knocked out encounter waits again on the next visit.
    world.flag(flags[1])
    observe_events(world.store, snap, world.memory)
    assert not world.event(flags[1])
    capture(world.store, dex)
    world.flag(flags[1])
    events, _ = observe_events(world.store, snap, world.memory)
    assert events[0].title.startswith('Caught the returning') and returned_events(world.store) == set()
    # An older checkpoint from the open window is closed again.
    world.flag(flags[1], False)
    observe_events(world.store, snap, world.memory)
    assert all(world.event(flag) for flag in flags)
    if key == 'sudowoodo':
        assert world.byte('wVariableSprites', 4) == 0x26


def test_a_reload_from_before_an_event_return_writes_it_again_without_a_second_notice(world):
    from pokesim import rewards
    from pokesim.gen2.returns import observe_events, returned_events
    snap = world.snapshot
    play = [500]
    world.store.clock = lambda: play[0]
    for flag in ('EVENT_FOUGHT_SUDOWOODO', 'EVENT_ROUTE_36_SUDOWOODO'):
        world.flag(flag)
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    world.walk(60)
    original = bytes(world.memory.raw)
    events, changed = observe_events(world.store, snap, world.memory)
    assert changed and events[0].title == 'Sudowoodo has returned!'
    returned = bytes(world.memory.raw)
    # A save from after the return already holds its encounter.
    assert rewards.rewound(world.store, {'play_clock': {'frames': 600}}) == []
    # A save from before it does not, so the claim opens and the encounter is written again.
    world.memory.raw[:] = original
    assert rewards.rewound(world.store, {'play_clock': {'frames': 400}}) == [('event', 'sudowoodo')]
    assert returned_events(world.store) == set()
    play[0] = 450
    assert observe_events(world.store, snap, world.memory) == ([], True)
    assert bytes(world.memory.raw) == returned and returned_events(world.store) == {185}


def test_a_restart_lets_the_new_games_sudowoodo_wait_for_its_story_battle(world):
    from pokesim.gen2.returns import observe_events, returned_events
    snap = world.snapshot
    for flag in ('EVENT_FOUGHT_SUDOWOODO', 'EVENT_ROUTE_36_SUDOWOODO'):
        world.flag(flag)
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    world.walk(60)
    observe_events(world.store, snap, world.memory)
    assert returned_events(world.store) == {185}
    world.store.restart(2, {})
    world.walk(110)
    assert returned_events(world.store) == set()
    # A new game that has not fought Sudowoodo keeps its tree where the story put it.
    for flag in ('EVENT_FOUGHT_SUDOWOODO', 'EVENT_ROUTE_36_SUDOWOODO'):
        world.flag(flag, False)
    before = bytes(world.memory.raw)
    assert observe_events(world.store, snap, world.memory) == ([], False)
    assert bytes(world.memory.raw) == before and returned_events(world.store) == set()


def test_route_37_twins_keep_their_sprite_while_sudowoodo_is_out(world):
    from pokesim.gen2.returns import observe_events
    data, snap = world.data, world.snapshot
    world.flag('EVENT_FOUGHT_SUDOWOODO')
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    world.walk(60)
    observe_events(world.store, snap, world.memory)
    assert world.byte('wVariableSprites', 4) == 0x52
    # The twins' map loads with their own sprite, and its south edge loads Sudowoodo for Route 36.
    for name, y, sprite in (('ROUTE_36', 2, 0x26), ('ROUTE_37', 6, 0x26), ('ROUTE_37', 15, 0x52),
                            ('ECRUTEAK_CITY', 6, 0x26), ('ROUTE_36', 9, 0x52), ('VIOLET_CITY', 6, 0x52)):
        snap.map, snap.y = data.map_ids[name], y
        observe_events(world.store, snap, world.memory)
        assert world.byte('wVariableSprites', 4) == sprite, (name, y)
    # Once it is caught again, the sprite belongs to the twins.
    capture(world.store, 185)
    world.flag('EVENT_ROUTE_36_SUDOWOODO')
    observe_events(world.store, snap, world.memory)
    assert world.byte('wVariableSprites', 4) == 0x26


@pytest.mark.parametrize('flag, visible', [
    ('EVENT_ROUTE_36_SUDOWOODO', 'ROUTE_36'), ('EVENT_VERMILION_CITY_SNORLAX', 'VERMILION_CITY')])
def test_returned_statics_block_their_tile_but_keep_the_gate_open(data, flag, visible):
    from pokecore.gen2.maps import travel_collision
    mid = data.map_ids[visible]
    shown = SimpleNamespace(event=lambda name: name != flag, map=mid)
    hidden = SimpleNamespace(event=lambda name: True, map=mid)
    assert travel_collision(data, shown, mid, data.maps[mid]['collision']) != travel_collision(
        data, hidden, mid, data.maps[mid]['collision'])
    gate = data.map_ids['VICTORY_ROAD_GATE']
    assert travel_collision(data, shown, gate, data.maps[gate]['collision']) == travel_collision(
        data, hidden, gate, data.maps[gate]['collision'])


def test_returns_wait_for_safe_moments_and_respect_disabled_settings(world, monkeypatch):
    from pokesim import config
    from pokesim.gen2.returns import claims, observe, observe_events
    snap = world.snapshot
    world.flag('EVENT_FOUGHT_SNORLAX')
    snap.hall_of_fame_count = 0
    world.walk(1000)
    assert observe_events(world.store, snap, world.memory) == ([], False)
    snap.hall_of_fame_count = 1
    monkeypatch.setattr(config, 'EVENT_RETURN_STEPS', 0)
    observe_events(world.store, snap, world.memory)
    world.walk(5000)
    assert observe_events(world.store, snap, world.memory) == ([], False)
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 0)
    snap.owned = {249}
    assert observe(world.store, snap, world.memory) == ([], False)
    assert claims(world.store) == (set(), set())
    monkeypatch.setattr(config, 'LEGENDARY_RETURN_STEPS', 100)
    snap.in_battle = 1
    observe(world.store, snap, world.memory)
    world.walk(5100)
    assert observe(world.store, snap, world.memory) == ([], False)


def test_policy_returns_to_catch_returned_legendaries(data):
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import legends
    from pokesim.planning.stance import CATCH, FLEE, HUNT, Encounter, stance
    flags = {'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_RELEASED_THE_BEASTS', 'EVENT_FOUGHT_HO_OH', 'EVENT_FOUGHT_SUICUNE'}
    wing = data.items['RAINBOW_WING' if data.game == 'silver' else 'SILVER_WING']
    policy = SimpleNamespace(data=data, collection={}, returned=set(),
                             person=lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0))
    snapshot = SimpleNamespace(owned={243, 244, 245, 249, 250, 251}, can_catch=True, items=((wing, 1),),
                               event=lambda name: name in flags, roamers=(), map=data.map_ids['NEW_BARK_TOWN'],
                               party=[], stored=[], pockets={'balls': [(data.items['ULTRA_BALL'], 20)]})
    assert legends(policy, snapshot, Goal) is None
    policy.returned = {249}
    # The rung for legendaries missing from the Pokédex leaves a walking return to its own priced rung.
    assert legends(policy, snapshot, Goal) is None
    goal = legends(policy, snapshot, Goal, returned={249})
    # The trip is a hunt, so it runs from the other wild battles on its way. As a story goal it fought
    # each one, ran its lead's strong attacks out on Route 41 and turned back to heal, again and again.
    assert goal.key == 'legend_lugia' and goal.kind == HUNT
    assert stance(goal.kind, Encounter(wild=True), ledger=None) is FLEE
    assert stance(goal.kind, Encounter(wild=True, wanted=True), ledger=None) is CATCH
    rainbow = data.items['RAINBOW_WING']
    flags -= {'EVENT_FOUGHT_HO_OH'}
    policy.returned, snapshot.items = {250}, ((wing, 1), (rainbow, 1))
    goal = legends(policy, snapshot, Goal, returned={250})
    assert goal.key == 'legend_ho_oh' and goal.kind == HUNT
    if data.game == 'crystal':
        flags -= {'EVENT_FOUGHT_SUICUNE'}
        flags |= {'EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER'}
        policy.returned = {245}
        # A walking return of an owned Suicune clears its fought flag, but only its own trip goes back for it.
        assert legends(policy, snapshot, Goal) is None
        goal = legends(policy, snapshot, Goal, returned={245})
        assert goal.key == 'legend_suicune' and goal.kind == HUNT


def test_the_rainbow_wing_waits_for_beasts_the_player_holds(data):
    """Crystal's Tin Tower sage stands there to give the Rainbow Wing only while the party or a PC box
    holds all three beasts with the player's trainer ID (pret BeastsCheck)."""
    if data.game != 'crystal':
        pytest.skip('Only Crystal gives the Rainbow Wing at the Tin Tower')
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.quests import legends

    class Bus:
        def __getitem__(self, key):
            return (4660).to_bytes(2, 'big')  # Every read, wPlayerID among them, answers trainer ID 4660.

    flags = {'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_FOUGHT_SUICUNE'}
    policy = SimpleNamespace(data=data, collection={}, returned=set(), decisions=0, memory=Bus(),
                             person=lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 0, 0))
    beasts = [SimpleNamespace(species=species, trainer_id=4660) for species in (243, 244, 245)]
    snapshot = SimpleNamespace(owned={243, 244, 245, 249, 251}, can_catch=True, items=((data.items['SILVER_WING'], 1),),
                               event=lambda name: name in flags, roamers=(), map=data.map_ids['NEW_BARK_TOWN'],
                               party=beasts[:1], stored=beasts[1:], pockets={'balls': [(data.items['ULTRA_BALL'], 20)]})
    assert legends(policy, snapshot, Goal).key == 'rainbow_wing'
    # A Raikou that came in a trade has another trainer's ID, so the sage is not there to talk to.
    beasts[0].trainer_id = 1
    goal = legends(policy, snapshot, Goal)
    assert goal is None or goal.key != 'rainbow_wing'


def test_a_walking_return_of_an_owned_legendary_waits_behind_open_work(data, monkeypatch):
    """Issue #651: a Gold run went to each walking return of an owned legendary ahead of all other work,
    started the battle and fled at once, since the battle keeps such a return only for a better roll."""
    from pokesim.gen2 import quests
    from pokesim.gen2.collection import journey
    from pokesim.gen2.policy import Goal
    from tests.test_gen2_less_waiting import clock, expedition, lead, mon, snapshot, stub_activities
    lugia = Goal('legend_lugia', 'Seek Lugia in the Whirl Islands', 'WHIRL_ISLAND_LUGIA_CHAMBER', 9, 9)
    train = Goal('collection_train', 'Train MON toward level 100', 'SILVER_CAVE_ROOM_1', 9, 31)
    # The PC holds a Lugia, so the return is only a better roll (values.delivered_return).
    state = snapshot([lead()], [mon(249, box=2, dvs=(12, 12, 12, 12, 12), level=60)])
    asked = []

    def legends(policy, snapshot, Goal, returned=frozenset()):
        asked.append(set(returned))
        return lugia if 249 in returned else None

    def plan():
        policy = expedition(data)
        policy.returned = {249}
        return policy

    stub_activities(monkeypatch, **{'training.journey': train})
    monkeypatch.setattr(quests, 'legends', legends)
    assert journey(plan(), state, clock(), Goal).key == 'collection_train'
    # The rung for legendaries missing from the Pokédex never plans the return, and the training goal
    # is priced ahead of the return's own rung, so that rung is not built.
    assert asked == [set()]
    # With nothing else open, the return's own rung plans the trip, ahead of a patrol.
    asked.clear()
    patrols = stub_activities(monkeypatch)
    monkeypatch.setattr(quests, 'legends', legends)
    assert journey(plan(), state, clock(), Goal).key == 'legend_lugia' and not patrols
    assert {249} in asked


def test_a_walking_return_is_priced_as_a_better_roll_unless_a_plan_needs_the_copy(data):
    from pokesim.gen2.collection import return_price
    from pokesim.gen2.postgame import best_tail
    from pokesim.planning import values
    from pokesim.planning.arbiter import Tier
    from tests.test_gen2_less_waiting import lead, mon, snapshot
    policy = SimpleNamespace(data=data, demand={})
    state = snapshot([lead()], [mon(249, box=2, dvs=(12, 12, 12, 12, 12), level=60)])
    tier, value = return_price(policy, state, 249)
    # Delivered with no date read, it is new: one better-DV catch with no weeks of wait added.
    assert (tier, value) == (Tier.UPGRADE, values.quality_catch(best_tail(data, state, 249)))
    assert value < values.NEW_ENTRY
    # A trade or breeding plan that asks for another Lugia makes the copy itself the work.
    policy.demand = {249: 1}
    assert return_price(policy, state, 249) == (Tier.PROGRESS, values.NEW_ENTRY)


def test_returned_statics_make_room_and_need_a_ball_before_the_trip(data):
    from pokesim.gen2.kanto import journey as kanto
    from pokesim.gen2.policy import Goal, Policy
    policy = Policy(data)
    policy.storage_goal = lambda snapshot: Goal('box', 'box', 'GOLDENROD_POKECENTER_1F', 3, 3, 'up')
    policy.person = lambda snapshot, key, *args: Goal(key, key, 'PEWTER_GYM', 0, 0)
    shown = {'EVENT_ROUTE_36_SUDOWOODO', 'EVENT_VERMILION_CITY_SNORLAX', 'EVENT_TRAINERS_IN_CERULEAN_GYM'}
    # The party is full and the open box has no slot, while another box still does.
    snapshot = SimpleNamespace(event=lambda name: name not in shown, can_catch=False, frame=0, badges=0xFFFF,
                               map=data.map_ids['VERMILION_CITY'], pockets={'balls': [(data.items['POKE_BALL'], 5)]},
                               box_counts=(20,) * 13 + (12,))
    mem = SimpleNamespace(byte=lambda name: 0xFF)
    assert kanto(policy, snapshot, mem, Goal).label == 'Make room for Snorlax'
    snapshot.can_catch = True
    assert kanto(policy, snapshot, mem, Goal).key == 'snorlax'
    # Only the reserved Master Ball is left, so the trip waits instead of knocking Snorlax out.
    snapshot.pockets = {'balls': [(data.items['MASTER_BALL'], 1)]}
    assert kanto(policy, snapshot, mem, Goal).key != 'snorlax'
    # Inside the League the rooms only lead forward, so the run finishes first.
    snapshot.pockets = {'balls': [(data.items['POKE_BALL'], 5)]}
    snapshot.map = data.map_ids['LANCES_ROOM']
    assert kanto(policy, snapshot, mem, Goal).key != 'snorlax'


def test_static_legendary_trip_waits_while_only_the_reserved_master_ball_is_left(data):
    from pokesim.gen2.quests import ball_ready
    policy = SimpleNamespace(data=data, returned=set())
    roamer = {'species': 244, 'level': 40, 'map': data.map_ids['ROUTE_36']}
    master, ultra = data.items['MASTER_BALL'], data.items['ULTRA_BALL']
    snapshot = SimpleNamespace(owned={243, 245}, roamers=(roamer,), money=0, pockets={'balls': [(master, 1)]})
    assert not ball_ready(policy, snapshot)
    snapshot.pockets = {'balls': [(master, 1), (ultra, 3)]}
    assert ball_ready(policy, snapshot)
    # With every beast caught, the Master Ball is free for Lugia or Ho-Oh.
    snapshot.pockets, snapshot.owned = {'balls': [(master, 1)]}, {243, 244, 245}
    assert ball_ready(policy, snapshot)


def test_static_legendary_trip_waits_for_an_affordable_ultra_ball_stock(data):
    from pokesim.gen2.quests import ball_ready, static_wanted, ultra_shortfall
    policy = SimpleNamespace(data=data, returned={249})
    ultra = data.items['ULTRA_BALL']
    snapshot = SimpleNamespace(owned={245, 249, 250}, roamers=(), money=50000, pockets={'balls': [(ultra, 3)]},
                               event=lambda name: False)
    # Every static legendary is owned and Lugia walks back. That return is worth only a better roll, so it
    # never starts a League run for money.
    assert not static_wanted(policy, snapshot)
    policy.returned, snapshot.owned = set(), set()
    assert static_wanted(policy, snapshot)
    # Money for ten Ultra Balls: shop before the trip.
    assert not ball_ready(policy, snapshot) and not ultra_shortfall(policy, snapshot)
    snapshot.pockets = {'balls': [(ultra, 10)]}
    assert ball_ready(policy, snapshot)
    # Too little money: the collection runs the League for prize money first.
    snapshot.money, snapshot.pockets = 3000, {'balls': [(ultra, 3)]}
    assert ultra_shortfall(policy, snapshot)


def test_only_gifts_and_trades_with_no_other_source_return(data):
    from pokesim.gen2.returns import offers
    keys = [row[0] for row in offers(data)]
    gifts = ['gift_eevee', 'gift_odd_egg', 'gift_dratini', 'gift_tyrogue'] if data.game == 'crystal' else [
        'gift_eevee', 'gift_tyrogue']
    # Kim's Aerodactyl is the only trade whose Pokémon cannot be caught or bred from a catch.
    assert keys == gifts + ['trade_5']


def test_a_gift_returns_after_walking_and_waits_for_the_new_copy(world):
    from pokesim import return_claims
    from pokesim.gen2.returns import EVENTS, event_status, observe_events, returned_events
    from pokesim.state import claims as ledger
    data, snap = world.data, world.snapshot
    snap.party, snap.stored = [SimpleNamespace(species=133)], []
    world.flag('EVENT_GOT_EEVEE')
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    assert world.store.get(EVENTS)['clocks']['gift_eevee']['next_at'] == 60
    world.walk(60)
    events, changed = observe_events(world.store, snap, world.memory)
    assert changed and events[0].title == 'Eevee gift available' and not world.event('EVENT_GOT_EEVEE')
    row = next(row for row in event_status(world.store)['activities'] if row['key'] == 'gift_eevee')
    assert row['ready'] and row['name'] == 'Eevee gift'
    # Gifts are walked to, never caught, so the policy's catch list stays as it was.
    assert returned_events(world.store) == set()
    # Bill hands over Eevee in his house. The visit completes once the new copy is held.
    snap.map = data.map_ids['BILLS_FAMILYS_HOUSE']
    observe_events(world.store, snap, world.memory)
    world.flag('EVENT_GOT_EEVEE')
    snap.party.append(SimpleNamespace(species=133))
    events, _ = observe_events(world.store, snap, world.memory)
    assert events[0].title == 'Completed the Eevee gift'
    assert return_claims.events(world.store.db)['gift_eevee']['state'] == ledger.CONSUMED
    # An older checkpoint from the open window is closed again.
    snap.map = data.map_ids['NEW_BARK_TOWN']
    world.flag('EVENT_GOT_EEVEE', False)
    observe_events(world.store, snap, world.memory)
    assert world.event('EVENT_GOT_EEVEE')


def test_an_observation_with_nothing_new_parses_no_clock_and_a_change_leaves_the_shared_one_alone(world, monkeypatch):
    from pokesim.gen2.returns import EVENTS, observe_events
    snap = world.snapshot
    snap.party, snap.stored = [SimpleNamespace(species=133)], []
    world.flag('EVENT_GOT_EEVEE')
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    shared = world.store.read(EVENTS)
    before = deepcopy(shared)
    parsed = []
    monkeypatch.setattr('pokesim.store._parse', lambda key, text: parsed.append(key) or json.loads(text))
    assert observe_events(world.store, snap, world.memory) == ([], False)
    assert set(parsed) <= {'cartridge-steps-v1'}
    world.walk(60)
    assert observe_events(world.store, snap, world.memory)[1]
    assert shared == before != world.store.read(EVENTS)


def test_a_gift_flag_without_a_new_copy_opens_again_away_from_the_room(world):
    from pokesim.gen2.returns import observe_events
    snap = world.snapshot
    snap.party, snap.stored = [], []
    world.flag('EVENT_GOT_TYROGUE_FROM_KIYO')
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    world.walk(60)
    observe_events(world.store, snap, world.memory)
    world.flag('EVENT_GOT_TYROGUE_FROM_KIYO')
    observe_events(world.store, snap, world.memory)
    assert not world.event('EVENT_GOT_TYROGUE_FROM_KIYO')


@pytest.mark.parametrize('flag, dex, title, gift', [
    ('EVENT_GOT_EEVEE', 133, 'Skipped the Eevee gift', True),
    ('EVENT_FOUGHT_SUDOWOODO', 185, 'Skipped the returning Sudowoodo', False)])
def test_a_return_or_gift_the_pc_would_release_is_skipped_and_journaled_once(world, flag, dex, title, gift):
    # Live, Gold released the returning Sudowoodo 11 seconds after catching it, and Eevee every 20 hours.
    from pokesim import return_claims
    from pokesim.gen2.returns import observe_events
    from pokesim.state import claims as ledger
    snap = world.snapshot
    snap.party, snap.stored = [SimpleNamespace(species=dex)], []
    world.flag(flag)
    world.walk(10)
    observe_events(world.store, snap, world.memory, keeps=lambda species, gift=False: False)
    asked = []
    for total in (60, 110):
        world.walk(total)
        events, changed = observe_events(world.store, snap, world.memory,
                                         keeps=lambda species, gift=False: asked.append((species, gift)) or False)
        assert [event.title for event in events] == ([title] if total == 60 else [])
        assert not changed and world.event(flag)
    rows = return_claims.events(world.store.db).values()
    # A gift is rated as the gift it arrives as, a returning encounter as the catch it becomes.
    assert asked == [(dex, gift)] * 2 and any(row['state'] == ledger.DECLINED for row in rows)
    # Once the PC would keep it, the next milestone opens it as before.
    world.walk(160)
    events, _ = observe_events(world.store, snap, world.memory, keeps=lambda species, gift=False: True)
    assert events[0].type == 'event_return' and events[0].title.endswith(('available', 'has returned!'))
    rows = return_claims.events(world.store.db).values()
    assert rows and all(row['state'] == ledger.DELIVERED for row in rows)


def test_the_emulators_pc_rating_does_not_freeze_the_return_check(world, monkeypatch):
    # A Gold adventure froze and stopped answering once a walking return came due: the PC rating
    # the emulator passes reads the store, and it ran inside the return check's own transaction.
    import threading
    from pokesim.gen2.release import BOX_CAPACITY, keeps_another
    from pokesim.gen2.returns import observe_events
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    snap = world.snapshot
    snap.party, snap.owned, snap.active_box, snap.box_counts = (), {185}, 0, (BOX_CAPACITY,) * 14
    snap.stored = (SimpleNamespace(species=185, egg=False, box=0, position=0, trainer_id=4321, dvs=(3,) * 5,
                                   level=20, held_item=0, experience=8000, stat_exp=(0,) * 5),)
    policy = SimpleNamespace(data=SimpleNamespace(species={185: {'name': 'Sudowoodo'}}, game='gold'), demand={},
                             collection={})
    world.store.attach(policy, 2)
    world.flag('EVENT_FOUGHT_SUDOWOODO')
    world.walk(10)
    observe_events(world.store, snap, world.memory, keeps=lambda species: False)
    world.walk(60)

    def keeps(dex):
        # The emulator's own wiring (gen2/emulator.py), with the store's release inputs attached.
        return keeps_another(policy, snap, dex)
    done = []
    check = threading.Thread(target=lambda: done.append(observe_events(world.store, snap, world.memory, keeps=keeps)),
                             daemon=True)
    check.start()
    check.join(10)
    if not done and type(world.store.lock) is type(threading.Lock()):
        # A plain Lock can be released from any thread, so the stuck check ends and teardown can close.
        world.store.lock.release()
    assert done, 'the return check waited on its own store lock'
    assert [event.title for event in done[0][0]] == ['Skipped the returning Sudowoodo']


def test_kims_aerodactyl_trade_reopens_and_makes_aerodactyl_worth_trading_for(world):
    from pokesim.gen2.npc_trades import trades, worth_trading
    from pokesim.gen2.returns import observe_events, returned_events
    data, snap = world.data, world.snapshot
    snap.party, snap.stored = [SimpleNamespace(species=142)], []
    world.memory.raw[data.symbols['wTradeFlags'][1]] = 1 << 5 | 1
    world.walk(10)
    observe_events(world.store, snap, world.memory)
    world.walk(60)
    events, changed = observe_events(world.store, snap, world.memory)
    assert changed and events[0].title == 'Aerodactyl exchange available'
    # Only Kim's bit opens. Mike's trade stays done.
    assert world.byte('wTradeFlags') == 1 and returned_events(world.store) == {142}
    kim = next(trade for trade in trades(data.game) if trade.index == 5)
    chansey = SimpleNamespace(species=113, egg=False, trainer_id=1, dvs=(0, 1, 2, 3, 4))
    # The only Chansey is wanted elsewhere, so it is kept until another is caught.
    policy = SimpleNamespace(returned={142}, demand={113: 1}, collection={'prerequisites': ()})
    one = SimpleNamespace(owned={142, 113}, party=(chansey,), stored=())
    assert not worth_trading(policy, one, kim)
    policy.demand = {}
    assert worth_trading(policy, one, kim)
    assert not worth_trading(policy, SimpleNamespace(owned={142, 113}, party=(), stored=()), kim)
    snap.party.append(SimpleNamespace(species=142))
    world.memory.raw[data.symbols['wTradeFlags'][1]] = 1 << 5 | 1
    events, _ = observe_events(world.store, snap, world.memory)
    assert events[0].title == 'Completed the Aerodactyl exchange' and returned_events(world.store) == set()
