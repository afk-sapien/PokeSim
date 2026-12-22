"""The Stats page shows the goal the decision made, in both generations.

The code that builds a training walk records what it trains on the walk's Goal (progress_events.Choice), a hunt
names what it looks for, and the goal watch keeps both for the pages. Each table below has one row for every kind
in its generation's rules, driven through the real goal builder and decision hook to the page's own payload.
"""
from contextlib import contextmanager
from dataclasses import replace
import io
import json
import logging
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from pokesim import invariants, statistics
from pokesim.gen2 import kinds as gen2_kinds
from pokesim.policies import kinds as gen1_kinds
from pokesim.policies import marathon
from pokesim.policies.collection import EVOS, Collection
from pokesim.progress_events import GoalWatch, encounter, trained
from pokesim.store import Store
from pokesim.strategy_data import ITEMS, MAPS
from pokesim.web.app import create_app
from test_battle_power import live, partner
from test_collection import sid
from test_gen2_goal_kinds import MARATHON
from test_generation_parity import gen1_adventure, gen2_adventure, gen2_data  # noqa: F401
from test_goal_kinds import PROJECTS

NOTHING = {'trainee': None, 'level': None, 'hunt': None}


def shown(emu, store):
    """What the Stats page gets for the running goal: the trainee's party slot and level, and the hunt's species,
    kind and method."""
    client = TestClient(create_app(emu, store))
    plan = client.get('/api/state?view=live').json()['strategy']
    hunt = client.get('/api/statistics').json()['hunt']
    return {'trainee': plan['trainee'], 'level': plan['trainee_goal'],
            'hunt': hunt and (hunt['species'], hunt['kind'], hunt['method'])}


def trains(slot, level):
    return {**NOTHING, 'trainee': slot, 'level': level}


def hunts(species, kind, method):
    return {**NOTHING, 'hunt': (species, kind, method)}


@pytest.fixture
def red(tmp_path):
    emu, store = gen1_adventure(tmp_path)
    store.clock = lambda: 7200
    emu.goal_watch = store.goal_watch = GoalWatch()
    yield emu, store
    store.close()


@pytest.fixture
def gold(tmp_path, gen2_data):  # noqa: F811
    emu, store = gen2_adventure(tmp_path, gen2_data)
    store.clock = lambda: 7200
    emu.goal_watch = store.goal_watch = GoalWatch()
    yield emu, store
    store.close()


def decide_red(emu, project, party=None, items=None):
    """One Red, Blue or Yellow decision under ``project``: its own goal builder, then the decision hook."""
    changes = {name: value for name, value in (('party', party), ('items', items)) if value is not None}
    emu.snapshot = replace(emu.snapshot, **changes)
    collection = emu.policy.collection
    collection.project = project
    emu.policy.goal = gen1_kinds.rules(project['method']).step(gen1_kinds.View(collection, emu.snapshot), project)
    invariants.decided(emu, emu.snapshot, emu.mem)
    return emu.policy.goal


def project_of(method, **changes):
    return {**next(row for row in PROJECTS if row['method'] == method), **changes}


BULBASAUR = 0x99
BY_LEVEL = next(evo for evo in EVOS[BULBASAUR] if evo['method'] == 'level')
EVOLVE = {'method': 'evolve', 'parent': BULBASAUR, 'species': BY_LEVEL['species'], 'evolution': BY_LEVEL,
          'box': None, 'key': 'evolve'}
STARYU = partner('STARYU', level=15)
STONE = {'method': 'evolve', 'parent': STARYU['species'], 'species': EVOS[STARYU['species']][0]['species'],
         'evolution': EVOS[STARYU['species']][0], 'box': None, 'key': 'stone'}
READY = partner('STARYU', level=50, moves=[57, 105, 129, 113])
WATER = ((ITEMS['WATER_STONE'], 1),)
TRAIN = {'method': 'train', 'parent': BULBASAUR, 'family': [BULBASAUR], 'target_level': 30, 'key': 'train'}
HELD = {'parent': BULBASAUR, 'family': [BULBASAUR], 'trainee_key': None, 'trainee_nick': 'BULBASAUR',
        'scoped_partner': False, 'box': None}


def owned(mon):
    """A party record of ``mon`` with a trainer, which a caught Pokémon always has."""
    return replace(live(mon), trainer_id=100)


# Every Gen I kind: the project, the party and bag it runs with, the goal its builder makes, and
# what the page shows.
GEN1 = [
    ('grass', project_of('grass'), {}, 'collect_hunt', hunts(16, 'catch', 'grass')),
    ('grass', project_of('grass', dv_hunt=True), {}, 'collect_hunt', hunts(16, 'better', 'grass')),
    ('grass', project_of('grass', dv_hunt=True, partner=True), {}, 'collect_hunt', hunts(16, 'catch', 'grass')),
    ('surf', project_of('surf'), {}, 'collect_hunt', hunts(72, 'catch', 'surf')),
    ('fish', project_of('fish'), {}, 'collect_hunt', hunts(129, 'catch', 'old rod')),
    ('safari', project_of('safari', dv_hunt=True), {}, 'collect_hunt', hunts(128, 'better', 'safari')),
    ('evolve', EVOLVE, {}, 'collect_train', trains(0, BY_LEVEL['requirement'])),
    # Past its evolution's level it evolves at the next level up, not at the species' lower minimum.
    ('evolve', EVOLVE, {'level': 20}, 'collect_train', trains(0, 21)),
    # It learns a move at level 17 before the stone, then nobody trains.
    ('evolve', STONE, {'party': (owned(STARYU),), 'items': WATER}, 'collect_train', trains(0, 17)),
    ('evolve', STONE, {'party': (owned(READY),), 'items': WATER}, 'collect_evolve', NOTHING),
    ('train', TRAIN, {}, 'collect_train', trains(0, 30)),
    ('static', project_of('static'), {}, 'collect_seafoam_current', NOTHING),
    ('gift', project_of('gift'), {}, 'collect_gift', NOTHING),
    ('trade', project_of('trade', give=BULBASAUR, fragment='GAMEBOY_KID'), {}, 'collect_trade', NOTHING),
    ('fossil', project_of('fossil'), {}, 'collect_fossil', NOTHING),
    ('return_fossil', project_of('return_fossil'), {}, 'collect_pickup', NOTHING),
    ('marathon', marathon.candidate() | {'key': 'marathon'}, {}, 'collect_marathon', NOTHING),
    ('rematch', project_of('rematch', **HELD), {}, 'collect_rematch', NOTHING),
    ('trainer', project_of('trainer', fragment='YOUNGSTER'), {}, 'collect_trainer', NOTHING),
    ('explore', project_of('explore'), {}, 'collect_explore', NOTHING),
    ('prize', project_of('prize'), {}, 'collect_coins', NOTHING),
    ('rod', project_of('rod', room='FUCHSIA_GOOD_ROD_HOUSE'), {}, 'collect_rod', NOTHING),
    ('amber', project_of('amber'), {}, 'collect_amber', NOTHING),
    ('day_care', project_of('day_care', **HELD), {}, 'collect_day_care', NOTHING),
]


def test_the_gen1_table_has_a_row_for_every_kind():
    assert {row[0] for row in GEN1} == set(gen1_kinds.RULES)


@pytest.mark.parametrize('method, project, held, key, page', GEN1, ids=lambda value: value if isinstance(value, str) else '')
def test_the_page_shows_the_goal_a_gen1_decision_made(red, method, project, held, key, page):
    emu, store = red
    party = held.get('party') or (replace(emu.snapshot.party[0], level=held.get('level', emu.snapshot.party[0].level)),)
    # The two kinds that first look for their Pokémon in the boxes find it at hand.
    with patch.object(Collection, 'trade_candidate', lambda self, s, p: {'party_index': 0}), \
            patch.object(Collection, 'day_care_move', staticmethod(lambda s, p: ('give',))):
        goal = decide_red(emu, dict(project), party, held.get('items'))
    assert goal.key == key
    assert shown(emu, store) == page


def test_a_gen1_trade_partner_hunt_says_it_is_for_the_trade(red):
    """The reason beside the hunt agrees with its kind, and nothing else about the goal differs."""
    plain, partner_hunt = (decide_red(red[0], project_of('grass', dv_hunt=True, **extra)) for extra in ({}, {'partner': True}))
    assert plain.reason.endswith('for more chances to find high DV partners')
    assert partner_hunt.reason.endswith('for a partner an in-game trade needs')
    assert partner_hunt == replace(plain, reason=partner_hunt.reason)


def test_the_page_shows_the_partner_a_gen1_errand_trains(red):
    """The errand that gives a promising partner some experience trains it to its next level."""
    from pokesim.policies.progression import Goal
    emu, store = red
    policy = emu.policy
    strong = owned(partner('STARMIE', level=40))
    weak = replace(owned(partner('PIKACHU', level=6)), experience=250)
    strong, weak = (replace(mon, hp=mon.max_hp) for mon in (strong, weak))
    # On Route 1, with grass in reach and the odds of a detour taken.
    emu.snapshot = replace(emu.snapshot, party=(strong, weak), map=MAPS['ROUTE_1'], x=12, y=8)
    policy.collection.project = None
    policy.rng.random = lambda: 0.0
    policy.detour.act(policy, emu.snapshot, emu.mem, Goal('story', 'Story', 'Story'))
    policy.goal = policy.detour.excursion[0]
    assert policy.goal.key == 'train_partner'
    invariants.decided(emu, emu.snapshot, emu.mem)
    assert shown(emu, store) == trains(1, 7)


def test_the_page_shows_the_partner_the_gen1_league_waits_for(red):
    """Before the League the plan raises the sturdy partner beside the strongest to the League's level, and
    says so while the party's strongest stands at level 60."""
    from pokesim.planning.losses import Losses
    from pokesim.planning.readiness import MARGIN
    from pokesim.policies.progression import BOSS_TABLE, Goal, boss_training
    emu, store = red
    ace, lapras = owned(partner('STARMIE', level=60)), owned(partner('LAPRAS', level=40))
    emu.snapshot = replace(emu.snapshot, party=(ace, lapras), map=MAPS['INDIGO_PLATEAU_LOBBY'], badges=255)
    emu.policy.collection.project = None
    emu.policy.goal = boss_training(emu.snapshot, Goal('league_lorelei', 'Challenge Lorelei', ''), Losses())
    assert emu.policy.goal.key == 'train_league_partner'
    invariants.decided(emu, emu.snapshot, emu.mem)
    assert shown(emu, store) == trains(1, BOSS_TABLE.league_row.ace - MARGIN)


def clock():
    return SimpleNamespace(byte=lambda name: {'wTimeOfDay': 1}.get(name, 0), memory=None)


def decide_gold(emu, build):
    """One Gold, Silver or Crystal decision: ``build`` returns the goal its own builder makes, then the hook."""
    policy = emu.policy
    # The walks take the tile in front of the player, since no map is loaded, and nothing waits at the PC.
    from pokesim.gen2 import training
    with patch.object(training, 'walk_points', lambda policy, snapshot, mid: [(5, 5, 0)]), \
            patch.object(training, 'site', lambda *args: 'ROUTE_29'):
        policy.goal = build(policy, emu.snapshot)
    invariants.reported(emu, emu.snapshot, lambda event: None)
    return policy.goal


def ready(emu, **changes):
    """The adventure with its one Pokémon holding the item its training walk calls for."""
    from pokesim.gen2 import training
    data, mon = emu.data, emu.snapshot.party[0]
    mon = replace(mon, held_item=data.items['EXP_SHARE'], **changes)
    emu.snapshot = replace(emu.snapshot, party=(mon,))
    project = {'identity': training.identity(mon), 'species': mon.species, 'item': None}
    wanted = training.held_wanted(emu.policy, emu.snapshot, project, mon, 'ROUTE_29')
    if wanted != mon.held_item:
        mon = replace(mon, held_item=wanted)
        emu.snapshot = replace(emu.snapshot, party=(mon,))
    return mon, project


def training_goal(emu, terminal, **fields):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    mon, project = ready(emu)
    emu.policy.collection['training'] = gen2_kinds.project({**project, 'terminal': terminal, **fields})
    return decide_gold(emu, lambda policy, snapshot: training.journey(policy, snapshot, clock(), Goal, terminal=terminal))


def activity_goal(emu, activity):
    from pokesim.gen2 import postgame
    from pokesim.gen2.policy import Goal

    def build(policy, snapshot):
        data = postgame.state(policy)
        data['activity'] = record = gen2_kinds.start(gen2_kinds.activity(activity), activity)
        with patch('pokesim.gen2.collection.encounter_points', lambda *args, **kwargs: [(5, 5, None)]):
            return gen2_kinds.activity(record).step(policy, snapshot, clock(), Goal, data, record)
    return decide_gold(emu, build)


def row_of(emu, species):
    return {'map': emu.snapshot.map, 'species': species, 'method': 'grass', 'time': 'any', 'chance': 30, 'started': 40}


def gen2_hunt(emu):
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    emu.policy.collection['target'] = gen2_kinds.target({**row_of(emu, 19), 'level': 3})
    with patch.object(collection, 'encounter_points', lambda *args, **kwargs: [(5, 5, None)]):
        return decide_gold(emu, lambda policy, snapshot: collection.hunt(policy, snapshot, Goal))


def gen2_train(emu):
    mon, project = ready(emu)
    return activity_goal(emu, {'kind': 'train', 'identity': project['identity'], 'species': mon.species,
                               'level_goal': 40})


# Every Gen II kind: how its decision is made, the goal its builder makes, and what the page shows.
GEN2 = {
    'hunt': (gen2_hunt, 'collection_hunt', hunts(19, 'catch', 'grass')),
    'training': (lambda emu: training_goal(emu, False, target=2), 'collection_train', trains(0, 16)),
    'training.terminal': (lambda emu: training_goal(emu, True, target=1, level_goal=30), 'collection_train',
                          trains(0, 30)),
    'postgame.quality': (lambda emu: activity_goal(emu, {'kind': 'quality', 'species': 16, 'row': row_of(emu, 16),
                                                         'started': 40, 'seen': [], 'caught': 0}),
                         'collection_hunt', hunts(16, 'better', 'grass')),
    'postgame.shiny': (lambda emu: activity_goal(emu, {'kind': 'shiny', 'row': row_of(emu, None), 'started': 40,
                                                       'shinies': 0, 'encounters': 0, 'in_battle': False}),
                       'collection_hunt', hunts(None, 'shiny', 'grass')),
    'postgame.train': (gen2_train, 'collection_train', trains(0, 40)),
    'postgame.marathon': (lambda emu: activity_goal(emu, MARATHON), ..., NOTHING),
    'postgame.league': (lambda emu: activity_goal(emu, {'kind': 'league'}), ..., NOTHING),
    # A record of a kind an older save had, which walks its row as a search (kinds.Activity).
    'postgame': (lambda emu: activity_goal(emu, {'kind': 'older', 'row': row_of(emu, None), 'started': 40}),
                 'collection_hunt', NOTHING),
}


def test_the_gen2_table_has_a_row_for_every_kind():
    assert set(GEN2) == set(gen2_kinds.RULES)


@pytest.mark.parametrize('kind', GEN2)
def test_the_page_shows_the_goal_a_gen2_decision_made(gold, kind):
    emu, store = gold
    decision, key, page = GEN2[kind]
    goal = decision(emu)
    if key is not ...:
        assert goal.key == key
    assert shown(emu, store) == page


def test_gen2_counts_a_trainee_past_its_evolution_level_toward_its_next_level(gold):
    from pokesim.gen2 import training
    from pokesim.gen2.policy import Goal
    emu, store = gold
    mon, project = ready(emu, level=20)
    emu.policy.collection['training'] = gen2_kinds.project({**project, 'terminal': False, 'target': 2})
    decide_gold(emu, lambda policy, snapshot: training.journey(policy, snapshot, clock(), Goal))
    assert shown(emu, store) == trains(0, 21)


class Blank:
    """Raw memory that reads as zeros in every bank."""

    def __getitem__(self, index):
        return bytes(index[1].stop - index[1].start) if isinstance(index[1], slice) else 0


def test_gen2_names_the_trainee_only_while_its_walk_runs(gold, monkeypatch):
    """The training project stays set while a legend's lead step or the Bug-Catching Contest holds the plan. Those
    decisions train nobody, and a walk that raises the sleeper for a roaming beast names it, whichever rung asks."""
    from pokesim.gen2 import contest, quests
    from pokesim.gen2.policy import Goal
    emu, store = gold
    data, policy = emu.data, emu.policy
    training_goal(emu, True, target=1, level_goal=30)
    assert shown(emu, store) == trains(0, 30)
    policy.memory = Blank()
    raikou, sleep_powder = 243, 79
    sleeper = replace(emu.snapshot.party[0], moves=(sleep_powder, 0, 0, 0))
    base = replace(emu.snapshot, party=(sleeper,),
                   roamers=({'species': raikou, 'level': 40, 'map': data.map_ids['ROUTE_42'], 'hp': 100},))
    # Every step before the static legends and the beasts is done, and Lugia waits only where the test says so.
    monkeypatch.setattr(quests, 'static_gate', lambda *args, **kwargs: None)
    monkeypatch.setattr(quests, 'static_due', lambda *args, **kwargs: due)
    due = set()

    def decide(build, **changes):
        policy.menu = None
        emu.snapshot = replace(base, **changes)
        goal = decide_gold(emu, build)
        assert policy.collection['training']
        return goal.key, shown(emu, store)

    def legends(policy, snapshot):
        return quests.legends(policy, snapshot, Goal)

    def returned(policy, snapshot):
        return quests.legends(policy, snapshot, Goal, returned={raikou})

    assert decide(legends) == ('collection_train', trains(0, 30))
    assert decide(returned, owned=frozenset({1, raikou})) == ('collection_train', trains(0, 30))
    # A sleeper fast and sturdy enough already only moves to the front.
    fast = {'party': (replace(sleeper, moves=(33, 0, 0, 0), dvs=(1,) * 5),
                      replace(sleeper, level=100, stats=(300,) * 6))}
    assert decide(legends, **fast) == ('collection_roam_lead', NOTHING)
    assert decide(returned, owned=frozenset({1, raikou}), **fast) == ('collection_roam_lead', NOTHING)
    due = {249}
    balls = {'pockets': {'balls': ((data.items['ULTRA_BALL'], 20),)}}
    assert decide(legends, **fast, **balls) == ('collection_static_lead', NOTHING)
    monkeypatch.setattr(contest, 'Memory', lambda memory, data: SimpleNamespace(
        byte=lambda name: {'wCurDay': 2}.get(name, 0)))
    assert decide(lambda policy, snapshot: contest.journey(policy, snapshot, Goal, force=True)) == (
        'contest_enter', NOTHING)
    emu.snapshot = base
    training_goal(emu, True, target=1, level_goal=30)
    assert shown(emu, store) == trains(0, 30)


def a_trade_shows_nothing(emu, store, page):
    """A trade preparation decides without the goal watch, which still holds what it interrupted. It ends at the
    Cable Club, where the game waits for the exchange and decides nothing. ``page`` is back once that ends too."""
    assert shown(emu, store) == page
    emu.preparation = SimpleNamespace(details=lambda strategy: strategy)
    assert shown(emu, store) == NOTHING
    store.set('trade_hold', {'id': 'x', 'source': 'auto.state', 'phase': 'prepared'})
    emu.preparation = None
    assert shown(emu, store) == NOTHING
    store.set('trade_hold', None)
    assert shown(emu, store) == page


def test_a_gen1_trade_names_no_trainee(red):
    decide_red(red[0], dict(TRAIN))
    a_trade_shows_nothing(*red, trains(0, 30))


def test_a_gen2_trade_names_no_trainee(gold):
    training_goal(gold[0], True, target=1, level_goal=30)
    a_trade_shows_nothing(*gold, trains(0, 30))


def test_the_page_shows_the_walk_and_not_the_hunt_it_interrupts(gold):
    """A kept hunt target stays the goal's key while a training walk holds the plan. The page shows the walk, and
    the hunt with its counts again once a decision hunts."""
    emu, store = gold
    gen2_hunt(emu)
    encounter(store, 19)
    training_goal(emu, True, target=1, level_goal=30)
    assert emu.goal_watch.hunt and shown(emu, store) == trains(0, 30)
    gen2_hunt(emu)
    assert shown(emu, store) == hunts(19, 'catch', 'grass')
    assert statistics.running_hunt(store, str, str)['encounters'] == 1


def test_the_page_shows_no_hunt_while_gen2_changes_boxes_for_it(gold):
    """A full party switches boxes before the active one runs out. The hunt target stays the goal's key through
    that errand, and the hunt is back with its counts once a decision hunts."""
    from pokesim.gen2 import collection
    from pokesim.gen2.policy import Goal
    emu, store = gold
    gen2_hunt(emu)
    encounter(store, 19)
    found, base = emu.snapshot, emu.goal_watch.start
    emu.snapshot = replace(found, party=found.party * 6, box_counts=(19,) + (0,) * 13)
    emu.policy.completed = {'red': True}
    goal = decide_gold(emu, lambda policy, snapshot: collection.holds(policy, snapshot, None, Goal))
    assert goal.key == 'collection_box' and emu.goal_watch.hunt
    assert shown(emu, store) == NOTHING
    emu.snapshot = found
    gen2_hunt(emu)
    assert shown(emu, store) == hunts(19, 'catch', 'grass')
    assert statistics.running_hunt(store, str, str)['encounters'] == 1 and emu.goal_watch.start == base


def test_the_page_shows_no_hunt_while_gen1_heals_for_it(red):
    """The project stays the goal's key while the party walks to a Pokémon Center and back."""
    emu, store = red
    decide_red(emu, project_of('grass'))
    encounter(store, 16)
    whole, policy = emu.snapshot, emu.policy
    emu.snapshot = replace(whole, party=(replace(whole.party[0], hp=1),))
    policy.heal.update(policy, emu.snapshot)
    policy.goal, _ = policy.heal.offer(policy, emu.snapshot)
    invariants.decided(emu, emu.snapshot, emu.mem)
    assert policy.goal.key == 'heal' and emu.goal_watch.hunt
    assert shown(emu, store) == NOTHING
    decide_red(emu, project_of('grass'), whole.party)
    assert shown(emu, store) == hunts(16, 'catch', 'grass')
    assert statistics.running_hunt(store, str, str)['encounters'] == 1


def test_a_gen1_trade_shows_no_hunt(red):
    decide_red(red[0], project_of('grass'))
    a_trade_shows_nothing(*red, hunts(16, 'catch', 'grass'))


def test_a_gen2_trade_shows_no_hunt(gold):
    gen2_hunt(gold[0])
    a_trade_shows_nothing(*gold, hunts(19, 'catch', 'grass'))


def loading_names_no_trainee(emu, store, module, metadata, monkeypatch):
    """A loaded checkpoint holds the same Pokémon and no decision, so the pages name no trainee until the next one."""
    party = emu.snapshot.party
    assert shown(emu, store) == trains(0, 30)
    monkeypatch.setattr(module, 'read_snapshot', lambda *args: emu.snapshot)
    monkeypatch.setattr(module, 'open_state', lambda path: io.BytesIO(b'state'))
    monkeypatch.setattr('pokesim.rewards.initialize', lambda *args: None)
    emu.pb, emu.audio = Mock(), Mock()
    emu.rom_sha1 = 'rom'
    path = store.write_checkpoint(b'state', metadata) if metadata else store.states / 'legacy.state'
    path.touch()
    emu._load_state_file(path)
    assert emu.snapshot.party == party and shown(emu, store) == NOTHING


def test_a_gen1_checkpoint_load_names_no_trainee(red, monkeypatch):
    from pokesim import emulator
    emu, store = red
    decide_red(emu, dict(TRAIN))
    loading_names_no_trainee(emu, store, emulator, None, monkeypatch)
    # A save made in a battle: its decisions keep the goal the policy held before the load.
    invariants.decided(emu, emu.snapshot, emu.mem)
    assert shown(emu, store) == NOTHING
    decide_red(emu, dict(TRAIN))
    assert shown(emu, store) == trains(0, 30)
    invariants.decided(emu, emu.snapshot, emu.mem)
    assert shown(emu, store) == trains(0, 30)


def test_a_gen2_checkpoint_load_names_no_trainee(gold, monkeypatch):
    from pokesim.gen2 import emulator
    from pokecore.emulator_state import checkpoint_metadata
    emu, store = gold
    training_goal(emu, True, target=1, level_goal=30)
    emu._sync_clock = emu._publish_frame = Mock()
    emu._clock_reading = lambda: None
    emu._read = lambda: emu.snapshot
    emu.statistics = SimpleNamespace(previous=None)
    metadata = {**checkpoint_metadata(), 'generation': 2, 'rom_sha1': 'rom', 'frame': emu.frame,
                'policy_state': emu.policy.state_dict(), 'run_memory': {}, 'gen2_history': emu.history}
    loading_names_no_trainee(emu, store, emulator, metadata, monkeypatch)
    invariants.reported(emu, emu.snapshot, lambda event: None)
    assert shown(emu, store) == NOTHING
    training_goal(emu, True, target=1, level_goal=30)
    assert shown(emu, store) == trains(0, 30)
    invariants.reported(emu, emu.snapshot, lambda event: None)
    assert shown(emu, store) == trains(0, 30)


def test_the_mark_follows_a_gen1_trainee_or_names_no_one(red):
    decide_red(red[0], dict(TRAIN))
    mark_follows(red[0])


def test_the_mark_follows_a_gen2_trainee_or_names_no_one(gold):
    training_goal(gold[0], True, target=1, level_goal=30)
    mark_follows(gold[0])


def test_the_gen2_mark_and_the_party_come_from_one_reading(gold, monkeypatch):
    """The game reads the party again while a page builds its answer, here with the trainee moved to the back."""
    emu, store = gold
    training_goal(emu, True, target=1, level_goal=30)
    mon, details = emu.snapshot.party[0], emu.policy.details

    def moved():
        emu.snapshot = replace(emu.snapshot, party=(replace(mon, nick='OTHER', trainer_id=mon.trainer_id + 1), mon))
        return details()
    monkeypatch.setattr(emu.policy, 'details', moved)
    page = emu.status()
    assert page['game']['party'][page['strategy']['trainee']]['nick'] == mon.nick


def evolution(mon):
    """A Bulbasaur party record of either generation once it evolved, which also renames it."""
    return replace(mon, species=2 if hasattr(mon, 'egg') else BY_LEVEL['species'], nick='IVYSAUR')


def mark_follows(emu):
    """The party changes between decisions. The mark goes with the trainee to its new slot and through a level, and
    marks no one once it left or once two members match it with neither in its slot."""
    mon, watch = emu.snapshot.party[0], emu.goal_watch
    other = replace(mon, trainer_id=mon.trainer_id + 1)
    grown = replace(mon, level=mon.level + 1)
    assert trained(watch, (other, grown)) == (1, 30)
    assert trained(watch, (grown, mon)) == (0, 30)
    assert trained(watch, (other,)) == trained(watch, ()) == (None, None)
    assert trained(watch, (other, mon, grown)) == (None, None)
    # A member of its evolution family can share its trainer and DVs. Its own species goes first in any slot, and
    # the other answers only when no member of its species is left, as when the trainee evolved.
    evolved = evolution(mon)
    assert trained(watch, (evolved, mon)) == (1, 30)
    assert trained(watch, (evolved, other)) == trained(watch, (evolved, evolved)) == (0, 30)
    assert trained(watch, (other, evolved)) == (1, 30)
    assert trained(watch, (evolved, mon, grown)) == (None, None)
    # A new game starts with nobody in training.
    watch.restart()
    assert trained(watch, (mon,)) == (None, None)


def rows(store):
    return [tuple(row) for row in store.db.execute("SELECT kind, goal FROM progress_events WHERE kind = 'goal'")]


def test_the_choice_follows_a_decision_under_the_same_key(tmp_path):
    """A new trainee, or a heal, under an unchanged key reaches the page at that decision. It neither restarts the
    hunt nor writes a goal row."""
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    hunt, first, second = (16, 12, 'grass', 'catch'), object(), object()
    watch.observe(store, 'hunt', hunt=hunt, place=12, method='grass', choice=first)
    encounter(store, 16)
    started, base = watch.start, watch.base
    store.clock = lambda: 9000
    for choice in (second, first, None):
        watch.observe(store, 'hunt', hunt=hunt, place=12, method='grass', choice=choice)
        assert watch.choice is choice
    assert (watch.start, watch.base, watch.battles[0]) == (started, base, 1)
    assert statistics.running_hunt(store, str, str)['encounters'] == 1
    assert rows(store) == []


def test_the_choice_follows_a_decision_while_the_database_is_busy(tmp_path, monkeypatch):
    """The old goal waits for its row while the database is busy, and the page still shows this decision's
    trainee, or none for a heal."""
    from pokesim import progress_events
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    old, new = object(), object()
    watch.observe(store, 'train:1', choice=old)

    def busy(*args, **kwargs):
        error = sqlite3.OperationalError('database is locked')
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise error
    with monkeypatch.context() as patched:
        patched.setattr(progress_events, 'write', busy)
        for choice in (new, None):
            watch.observe(store, 'train:2', choice=choice)
            assert watch.choice is choice and watch.key == 'train:1'
    assert rows(store) == []
    watch.observe(store, 'train:2', choice=new)
    assert watch.key == 'train:2' and rows(store) == [('goal', 'train:1')]


def test_a_hunt_that_turns_to_a_better_copy_under_one_key_counts_from_there(tmp_path, caplog):
    """A catch and a search for a better copy of one species share a key, a map and a method. What the hunt looks
    for still tells them apart, so the second counts from its own start, and each end line names its own."""
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()

    def observe(aim, hunt=True):
        watch.observe(store, 'hunt', hunt=(16, 12, 'grass', aim) if hunt else None, place=12, method='grass')

    def counts():
        page = statistics.running_hunt(store, str, str)
        return page['kind'], page['encounters'], page['target']
    with caplog.at_level(logging.INFO, logger='pokesim.progress_events'):
        observe('catch')
        for species in (16, 21, 16):
            encounter(store, species)
        assert counts() == ('catch', 3, 2)
        observe('better')
        assert counts() == ('better', 0, 0)
        encounter(store, 16)
        assert counts() == ('better', 1, 1)
        observe(None, hunt=False)
    ends = [record.getMessage() for record in caplog.records if record.getMessage().startswith('A hunt ended: ')]
    assert [line.rsplit(', ', 1)[1] for line in ends] == ['catch', 'better']


@pytest.mark.parametrize('key', ['quality', 'other'], ids=['same key', 'other key'])
def test_a_page_read_while_a_hunt_begins_never_counts_the_searches_before_it(tmp_path, key):
    """The page reads on its own thread, here right after the decision read what the new hunt's key counted."""
    from pokesim.state.journal import add_encounters
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    with store.transaction() as db:
        for name in ('quality', 'other'):
            add_encounters(db, name, 0, 80, 4)
    watch.observe(store, 'quality', hunt=(16, 12, 'grass', 'better'), place=12, method='grass')
    reading, pages = store.reading, []

    @contextmanager
    def read_then_page():
        with reading() as db:
            yield db
        store.reading = reading
        pages.append(statistics.running_hunt(store, str, str))
    store.reading = read_then_page
    watch.observe(store, key, hunt=(19, 12, 'grass', 'better'), place=12, method='grass')
    pages.append(statistics.running_hunt(store, str, str))
    assert [page['encounters'] for page in pages] == [0, 0]


def page_thread(store, pages):
    """The page reads the hunt on a thread of its own from here on. It gets a moment to finish, and waits longer
    only where the game holds the store's lock."""
    page = threading.Thread(target=lambda: pages.append(statistics.running_hunt(store, str, str)))
    page.start()
    page.join(0.3)
    return page


def test_a_page_read_while_a_new_game_starts_never_shows_the_old_hunt_below_zero(tmp_path):
    """The restart empties the counts the old hunt's starting count is taken from, here with the page reading right
    after that commit. A restart that fails before it leaves the old hunt as it was."""
    from pokesim.state.journal import add_encounters
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    with store.transaction() as db:
        add_encounters(db, 'quality', 0, 80, 4)
    watch.observe(store, 'quality', hunt=(16, 12, 'grass', 'better'), place=12, method='grass')
    encounter(store, 16)
    durable, pages, threads = store.durable, [], []

    @contextmanager
    def failing():
        with durable() as db:
            yield db
            raise sqlite3.OperationalError('disk I/O error')

    @contextmanager
    def then_page():
        with durable() as db:
            yield db
        threads.append(page_thread(store, pages))
    store.durable = failing
    with pytest.raises(sqlite3.OperationalError):
        store.restart(1, {})
    assert statistics.running_hunt(store, str, str)['encounters'] == 1
    store.durable = then_page
    store.restart(1, {})
    threads[0].join()
    assert pages == [None]


def test_a_page_read_while_a_worker_restart_resumes_a_hunt_counts_from_the_hunts_own_start(tmp_path):
    """The decision that resumes a hunt reads what its key counted and then puts back the count it started from,
    here with the page reading between the two."""
    from pokesim.state.journal import add_encounters
    store = Store(tmp_path)
    store.clock = lambda: 7200
    hunt = (16, 12, 'grass', 'better')
    store.goal_watch = watch = GoalWatch().restore({'key': 'quality', 'last': 7000, 'hunt': hunt, 'base': [80, 4]})
    with store.transaction() as db:
        add_encounters(db, 'quality', 0, 90, 6)
    began, pages, threads = watch.began, [], []

    def then_page(*args):
        began(*args)
        threads.append(page_thread(store, pages))
    watch.began = then_page
    watch.observe(store, 'quality', hunt=hunt, place=12, method='grass')
    threads[0].join()
    assert [(page['encounters'], page['target']) for page in pages] == [(10, 2)]


def test_a_page_read_while_a_decision_files_its_encounters_counts_each_once(tmp_path):
    """The page reads on its own thread, here right before the decision's write and between the page's two reads."""
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    watch.observe(store, 'hunt', hunt=(16, 12, 'grass', 'catch'), place=12, method='grass')
    transaction, reading, pages = store.transaction, store.reading, []

    def page():
        pages.append(statistics.running_hunt(store, str, str)['encounters'])

    def page_then_write():
        store.transaction = transaction
        page()
        return transaction()

    @contextmanager
    def read_then_file():
        with reading() as db:
            yield db
        watch.flush(store)
    encounter(store, 16)
    store.transaction = page_then_write
    watch.flush(store)
    page()
    encounter(store, 16)
    store.reading = read_then_file
    page()
    page()
    assert pages == [1, 1, 2, 2]


def test_only_what_the_health_clock_told_apart_before_resets_it(tmp_path):
    """A partner catch and a search for a better copy were one hunt to the health clock before the hunt named
    what it looks for. Their turn starts the Stats counts again and leaves the last battle, so a hunt with no
    battle for a while is not called healthy by it. A plain catch that turns to a DV hunt still resets both."""
    from types import SimpleNamespace
    from pokesim.policies.collection import Collection
    store = Store(tmp_path)
    clock = SimpleNamespace(frames=1000)
    store.clock = lambda: clock.frames
    watch = GoalWatch()

    def observe(**flags):
        project = project_of('grass', **flags)
        hunt = Collection.hunt(SimpleNamespace(project=project))
        watch.observe(store, 'collection:grass:16', hunt=hunt, place=project.get('map'), method='grass')
        return watch.last, watch.start
    assert observe(dv_hunt=True, partner=True) == (1000, 1000)
    clock.frames = 9000
    assert observe(dv_hunt=True) == (1000, 9000)
    assert observe(dv_hunt=True) == (1000, 9000)
    clock.frames = 12000
    assert observe() == (12000, 12000)
    clock.frames = 15000
    assert observe(dv_hunt=True, partner=True) == (15000, 15000)


@pytest.mark.parametrize('kind, now, same', [
    # Red, Blue and Yellow named a better-copy search, and a partner catch for a trade, with this ending.
    ('grass.quality', ('grass.quality', 'better'), True),
    ('grass.quality', ('grass.quality', 'catch'), True),
    ('grass', ('grass', 'catch'), True),
    ('grass', ('grass.quality', 'better'), False),
    ('grass.quality', ('surf.quality', 'better'), False),
    # Gold, Silver and Crystal keep their kind's whole name.
    ('postgame.quality', ('postgame.quality', 'better'), True),
])
def test_a_save_from_before_the_hunt_named_what_it_looks_for_keeps_its_counts(tmp_path, kind, now, same):
    """0.7.15 saved the hunt as species, map and kind. The same hunt after the update counts on from its own
    start, and another hunt from the restart."""
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    from pokesim.state.journal import add_encounters
    with store.transaction() as db:
        add_encounters(db, 'hunt', 0, 90, 9)
    saved = json.loads(json.dumps({'key': 'hunt', 'last': 7000, 'hunt': [16, 12, kind], 'base': [80, 5]}))
    watch.restore(saved)
    watch.observe(store, 'hunt', hunt=(16, 12, *now), place=12, method='grass')
    page = statistics.running_hunt(store, str, str)
    assert (page['encounters'], page['target']) == ((10, 4) if same else (0, 0))


def test_a_hunt_whose_starting_count_could_not_be_read_shows_its_counts_as_unknown(tmp_path):
    """A failed read when a hunt begins leaves what its key counted before it unknown. Its counts stay
    unknown for the whole hunt, through a worker restart, and never take in the earlier searches'."""
    from pokesim.state.journal import add_encounters
    store = Store(tmp_path)
    store.clock = lambda: 7200
    store.goal_watch = watch = GoalWatch()
    with store.transaction() as db:
        add_encounters(db, 'quality', 0, 80, 4)
    hunt = (19, 'ROUTE_30', 'postgame.quality', 'better')
    reading = store.reading
    store.reading = lambda: (_ for _ in ()).throw(OSError('disk I/O error'))
    watch.observe(store, 'quality', hunt=hunt, place='ROUTE_30', method='grass')
    store.reading = reading
    encounter(store, 21)
    for _ in range(2):
        watch.observe(store, 'quality', hunt=hunt, place='ROUTE_30', method='grass')
        page = statistics.running_hunt(store, str, str)
        assert (page['species'], page['encounters'], page['target']) == (19, None, None)
    store.goal_watch = again = GoalWatch().restore(json.loads(json.dumps(watch.state_dict())))
    again.observe(store, 'quality', hunt=hunt, place='ROUTE_30', method='grass')
    assert statistics.running_hunt(store, str, str)['encounters'] is None
    # The next hunt reads its own start again.
    again.observe(store, 'quality', hunt=(16, 'ROUTE_29', 'postgame.quality', 'better'), place='ROUTE_29', method='grass')
    assert statistics.running_hunt(store, str, str)['encounters'] == 0


def test_a_goals_choice_never_tells_two_goals_apart():
    """Display data only: two goals that differ in their choice alone are one goal to every comparison in play."""
    from pokesim.gen2.policy import Goal as Gen2Goal
    from pokesim.policies.progression import Goal
    assert Goal('a', 'b', 'c', ()) == Goal('a', 'b', 'c', (), choice=object())
    assert Gen2Goal('a', 'b', 'ROUTE_29', 1, 1) == Gen2Goal('a', 'b', 'ROUTE_29', 1, 1, choice=object())
    assert 'choice' not in repr(Goal('a', 'b', 'c', (), choice=1))
