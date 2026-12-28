import random
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from pokesim import config
from pokesim.gen2 import collection as ladder_module
from pokesim.gen2.collection import ERRAND_FRAMES, Rungs
from pokesim.planning import arbiter, decide, pin, values
from pokesim.planning.arbiter import Tier
from pokesim.planning.pin import Pin
from pokesim.policies.collection import Collection
from pokesim.policies.navigation import Navigator
from pokesim.policies.progression import Goal
from pokesim.strategy_data import EVENTS, ITEMS, MAPS, SPECIES
from pokesim.web.app import create_app
from test_collection import state
from test_strategy import flags, mon

SPECIES_ID = {row['dex']: sid for sid, row in SPECIES.items()}


def entry(key, label, tier):
    """A picker row of a goal that can run now."""
    return {'key': key, 'label': label, 'tier': tier, 'feasible': True, 'why_not': None}


def postgame():
    c = Collection()
    c.completed_champion = True
    s = state(map=MAPS['ROUTE_1'])
    nav = Navigator()
    nav.update_story(s)
    return c, s, nav


PLAN = Goal('collect_plan', 'Plan', 'Plan')


def full_postgame():
    """A long post-game Red: every badge and rod, half the Pokédex, two copies of each in the PC."""
    species = SPECIES_ID
    party = tuple(mon(species=species[number], level=60, hp=200, max_hp=200, moves=moves, pp=(15,) * 4)
                  for number, moves in ((9, (57, 70, 15, 148)), (18, (19, 33, 0, 0)), (65, (94, 0, 0, 0)),
                                        (6, (53, 0, 0, 0)), (130, (57, 0, 0, 0)), (143, (34, 0, 0, 0))))
    owned = frozenset(range(1, 120))
    stored = tuple((i // 20, species[number], 30 + number % 30, '') for i, number in enumerate(sorted(owned) * 2))
    items = tuple((ITEMS[item], 50) for item in ('POKE_BALL', 'ULTRA_BALL', 'OLD_ROD', 'GOOD_ROD', 'SUPER_ROD'))
    beaten = [flag for flag in EVENTS if 'BEAT' in flag or flag.startswith('EVENT_GOT')]
    s = state(map=MAPS['CELADON_CITY'], party=party, owned=owned, seen=owned, badges=0xFF, money=500000,
              items=items, stored_pokemon=stored, event_flags=flags('EVENT_GOT_POKEDEX', *beaten))
    c = Collection()
    c.completed_champion = True
    nav = Navigator()
    nav.update_story(s)
    return c, s, nav


def test_the_picker_groups_rows_once_each_in_rank_order():
    rows = [('a:1', 'pidgey', 'Better Pidgey', Tier.PROGRESS), ('b', 'mew', 'Get Mew', Tier.PROGRESS),
            ('a:2', 'pidgey', 'Better Pidgey', Tier.FILLER), ('c', 'other', 'Get Mew', Tier.FILLER)]
    assert pin.grouped(rows) == [entry('a:1', 'Better Pidgey', 'progress'), entry('b', 'Get Mew', 'progress')]
    assert pin.grouped(rows, query=' MEW ') == [entry('b', 'Get Mew', 'progress')]
    assert len(pin.grouped([(str(i), i, f'Goal {i}', Tier.FILLER) for i in range(100)])) == pin.LIMIT


def gen2_policy(**extra):
    data = SimpleNamespace(map_ids={'HERE': 1})
    nav = SimpleNamespace(walk=lambda snapshot, target: [])
    return SimpleNamespace(data=data, nav=nav, collection={'target': None}, monitor_tables={}, menu=None,
                           completed={'red': 1}, decisions=10, clock=10, **extra)


def gen2_goal(key):
    return SimpleNamespace(key=key, label=f'Label {key}', map_name='HERE', x=1, y=1, face=None)


def weigh(owner):
    rungs = Rungs(owner, SimpleNamespace(map=1))
    rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: gen2_goal('hunt'))
    rungs.offer('league', Tier.FILLER, values.SMALL, ERRAND_FRAMES * 10, lambda: gen2_goal('league'))
    return rungs


def picked(rungs):
    pick = rungs.decision().pick
    return None if pick is None else pick.source


def settle_pin(rungs):
    rungs.settle(rungs.decision().pick)


def test_gen2_a_pinned_rung_is_asked_and_wins_but_not_over_upkeep():
    assert picked(weigh(gen2_policy(pin=None))) == 'hunt'
    owner = gen2_policy(pin=Pin('league:league', 'Label league'))
    rungs = weigh(owner)
    assert picked(rungs) == 'league' and 'league' in rungs.asked
    upkeep = Rungs(owner, SimpleNamespace(map=1))
    upkeep.offer('restock', Tier.UPKEEP, values.SMALL, ERRAND_FRAMES * 50, lambda: gen2_goal('restock'))
    upkeep.offer('league', Tier.FILLER, values.SMALL, ERRAND_FRAMES, lambda: gen2_goal('league'))
    assert picked(upkeep) == 'restock' and 'league' in upkeep.asked


def test_gen2_a_pin_starts_when_picked_and_clears_when_its_run_ends():
    owner = gen2_policy(pin=Pin('league:league', 'Label league'))
    settle_pin(weigh(owner))
    assert owner.pin.started
    rungs = Rungs(owner, SimpleNamespace(map=1))
    rungs.offer('hunt', Tier.PROGRESS, values.NEW_ENTRY, ERRAND_FRAMES, lambda: gen2_goal('hunt'))
    settle_pin(rungs)
    assert owner.pin is None and not ladder_module.pin_events(owner)


def test_gen2_a_pin_whose_rung_offers_something_else_is_dropped_and_journaled():
    owner = gen2_policy(pin=Pin('league:league', 'Label league'))
    rungs = Rungs(owner, SimpleNamespace(map=1))
    rungs.offer('league', Tier.FILLER, values.SMALL, ERRAND_FRAMES, lambda: None)
    settle_pin(rungs)
    assert owner.pin is None
    assert [row['title'] for row in owner.pin_events] == ['Gave up on Label league: not available now']


def test_gen2_a_pinned_rung_passes_every_check_and_a_parked_pin_says_why(monkeypatch):
    # A pin skips no check.
    owner = gen2_policy(pin=Pin('league:league', 'Label league'))
    owner.monitor_tables[ladder_module.STOOD_DOWN] = {'league': 1}
    monkeypatch.setattr(ladder_module, 'standing_down', lambda policy, key: key == ladder_module.rung_key('league'))
    rungs = weigh(owner)
    assert picked(rungs) == 'hunt' and 'league' not in rungs.asked
    settle_pin(rungs)
    assert owner.pin.to_dict() == {'key': 'league:league', 'label': 'Label league', 'started': False,
                                   'parked': {'kind': 'stood_down', 'detail': 'stood down'}}
    owner.monitor_tables.clear()
    owner.no_route_waiting = lambda goal: goal.key == 'league'
    rungs = weigh(owner)
    assert picked(rungs) == 'hunt' and 'league' in rungs.asked
    settle_pin(rungs)
    assert owner.pin.parked == decide.NO_ROUTE and not owner.pin.started
    assert not ladder_module.pin_events(owner)
    owner.no_route_waiting = lambda goal: False
    settle_pin(weigh(owner))
    assert owner.pin.started and owner.pin.parked is None
    owner.no_route_waiting = lambda goal: goal.key == 'league'
    settle_pin(weigh(owner))
    assert owner.pin is None
    assert [row['title'] for row in owner.pin_events] == ['Gave up on Label league: no route']


def test_gen2_a_decision_asked_outside_play_leaves_the_pin_as_it_was():
    # A Cable Club preparation asks the plan before each press on a release and undoes what it wrote.
    owner = gen2_policy(pin=Pin('league', 'Label league'))
    with ladder_module.undone(owner):
        settle_pin(weigh(owner))
        assert (owner.pin.key, owner.pin.started) == ('league:league', True)
    assert owner.pin == Pin('league', 'Label league')


def test_gen2_a_survey_lists_the_rungs_and_changes_nothing(monkeypatch):
    owner = gen2_policy(pin=None, rng=random.Random(5))
    before = owner.rng.getstate()

    def journey(policy, snapshot, mem, Goal):
        rungs = weigh(policy)
        policy.collection['target'] = 'changed'
        policy.rng.random()
        ladder_module.pin_events(policy).append({'title': 'noise'})
        policy.ladder_offers, policy.ladder_labels = rungs.candidates, rungs.labels
    monkeypatch.setattr(ladder_module, 'journey', journey)
    goals, reason = ladder_module.goal_list(owner, SimpleNamespace(map=1), None, None)
    assert reason is None
    assert goals == [entry('hunt:hunt', 'Label hunt', 'progress'), entry('league:league', 'Label league', 'filler')]
    assert owner.collection == {'target': None} and owner.rng.getstate() == before
    assert not hasattr(owner, 'pin_events') and not hasattr(owner, 'ladder_offers')


def gen2_offer(key, passive=False):
    return SimpleNamespace(key=key, tier=Tier.PROGRESS, passive=passive, expected_frames=ERRAND_FRAMES,
                           value=values.NEW_ENTRY)


# A Gen II policy reading a cartridge, as pin_goal needs one.
HERE = SimpleNamespace(map=1)


def test_gen2_lists_each_label_once_at_most_the_limit_and_pins_past_it(monkeypatch):
    from pokesim.gen2.policy import Policy
    offers = [gen2_offer(f'hunt:{i}') for i in range(60)]
    # Two rungs can offer the same want. The better ranked one is listed.
    labels = {offer.key: f'Catch Goal {i // 2}' for i, offer in enumerate(offers)}
    monkeypatch.setattr(ladder_module, 'survey', lambda *args: (offers, labels, None, []))
    owner = gen2_policy(pin=None)
    goals, reason = ladder_module.goal_list(owner, None, None, None)
    every, _ = ladder_module.goal_list(owner, None, None, None, limit=None)
    assert reason is None and len(goals) == pin.LIMIT and len(every) == 30 == len({g['label'] for g in every})
    assert every[1] == entry('hunt:2', 'Catch Goal 1', 'progress')
    assert ladder_module.goal_list(owner, None, None, None, query='goal 29') == (
        [entry('hunt:58', 'Catch Goal 29', 'progress')], None)
    assert ladder_module.goal_list(owner, None, None, None, query='mew') == ([], 'No goal matches that name')
    many = [gen2_offer(f'hunt:{i}') for i in range(45)]
    monkeypatch.setattr(ladder_module, 'survey', lambda *args: (many, {o.key: o.key for o in many}, None, []))
    picker = gen2_policy(pin=None, memory=bytearray(1))
    assert len(ladder_module.goal_list(picker, None, None, None)[0]) == pin.LIMIT
    assert Policy.pin_goal(picker, HERE, 'hunt:44').key == 'hunt:44'


def test_gen2_refuses_before_red_and_an_unknown_key_with_a_reason(monkeypatch):
    from pokesim.gen2.policy import Policy
    assert ladder_module.goal_list(SimpleNamespace(completed={}), None, None, None) == ([], 'Finish the story first')
    owner = gen2_policy(pin=None, memory=bytearray(1))
    owner.completed = {}
    with pytest.raises(ValueError, match='Finish the story first'):
        Policy.pin_goal(owner, HERE, 'hunt:hunt')
    owner.completed = {'red': 1}
    monkeypatch.setattr(ladder_module, 'survey',
                        lambda *args: ([gen2_offer('hunt:hunt')], {'hunt:hunt': 'Label hunt'}, None, []))
    with pytest.raises(ValueError, match=pin.CHOOSE):
        Policy.pin_goal(owner, HERE, 'league:league')
    assert owner.pin is None
    assert Policy.pin_goal(owner, HERE, 'hunt:hunt').label == 'Label hunt'


def test_gen2_the_picker_leaves_out_passive_goals_and_lists_the_ones_that_wait(monkeypatch):
    # The clock wait runs on any walk, so a manager cannot pick it.
    from pokesim.gen2.policy import Policy
    offers = [gen2_offer('clock:wait', passive=True), gen2_offer('hunt:hunt')]
    skipped = [('league', 'Run the League', decide.STOOD_DOWN), ('hunt:hunt', 'Label hunt', decide.NO_ROUTE)]
    monkeypatch.setattr(ladder_module, 'survey', lambda *args: (
        offers, {'clock:wait': 'Wait for the clock', 'hunt:hunt': 'Label hunt'}, None, skipped))
    owner = gen2_policy(pin=None, memory=bytearray(1))
    goals, reason = ladder_module.goal_list(owner, None, None, None)
    assert reason is None
    assert goals == [entry('hunt:hunt', 'Label hunt', 'progress'),
                     pin.entry('league', 'Run the League', None, decide.STOOD_DOWN)]
    with pytest.raises(ValueError, match=pin.CHOOSE):
        Policy.pin_goal(owner, HERE, 'clock:wait')
    held = Policy.pin_goal(owner, HERE, 'league')
    assert (held.label, held.parked, held.started) == ('Run the League', decide.STOOD_DOWN, False)


def test_gen2_a_pin_on_a_rung_that_stood_down_starts_on_the_goal_that_rung_offers_later():
    # The catalogue names a rung that stood down by the rung alone, so the pin takes the key of the goal
    # the rung offers once it can run again.
    owner = gen2_policy(pin=Pin('league', 'Run the League', parked=decide.STOOD_DOWN))
    rungs = weigh(owner)
    assert rungs.pinned('league:league') and not rungs.pinned('hunt:hunt')
    assert picked(rungs) == 'league'
    settle_pin(rungs)
    assert (owner.pin.key, owner.pin.started, owner.pin.parked) == ('league:league', True, None)


def test_gen2_an_unstick_drops_the_pin_and_journals_it():
    from pokesim.gen2.emulator import Emulator as Gen2
    from pokesim.gen2.policy import Policy
    from pokesim.runtime.supervision import MAX_RELOADS
    from test_supervision import ladder
    journal = []
    run = SimpleNamespace(pin=Pin('hunt:hunt', 'Label hunt'))
    run.drop_pin = lambda: Policy.drop_pin(run)
    emu = SimpleNamespace(policy=run, snapshot=SimpleNamespace(), supervisor=ladder(MAX_RELOADS, exhausted=True),
                          _reset_watch=lambda: None, _event=lambda event, snapshot: journal.append(event.title),
                          play_clock=SimpleNamespace(frames=0))
    Gen2._unstick(emu, 0, 'stuck')
    assert run.pin is None and journal == ['Gave up on Label hunt: stuck']


def test_gen2_loading_a_save_clears_the_pin(tmp_path, monkeypatch):
    from pokecore.emulator_state import checkpoint_metadata
    from pokesim.gen2 import emulator as module
    from pokesim.gen2.policy import Policy
    from pokesim.store import Store
    import io
    monkeypatch.setattr(module, 'read_snapshot', lambda *args: None)
    monkeypatch.setattr(module, 'open_state', lambda path: io.BytesIO(b'state'))
    emu = module.Emulator.__new__(module.Emulator)
    emu.store, emu.pb, emu.rom_sha1, emu.data = Store(tmp_path), Mock(), 'rom', None
    emu._sync_clock = Mock()
    seen = []
    from pokesim.policies.catch_watch import CatchWatch
    run = SimpleNamespace(pin=Pin('hunt:hunt', 'Label hunt'), on_restore=lambda: None, catch_watch=CatchWatch())

    def load(saved):
        seen.append(saved)
        # The policy's own load clears the pin, even of a save whose version it cannot read.
        Policy.load_state_dict(run, {'version': 0})
    run.load_state_dict = load
    emu.policy, emu.play_clock, emu.audio, emu._reset_watch, emu._publish_frame = run, Mock(), Mock(), Mock(), Mock()
    emu.statistics = SimpleNamespace(previous=None)
    emu.history = {}
    lock = {'base': 1_700_000_000.0, 'offset': 0.0, 'frames': 12, 'follow_frames': True}
    metadata = {**checkpoint_metadata(rtc_clock=lock), 'generation': 2, 'rom_sha1': 'rom', 'frame': 9,
                'policy_state': {}, 'run_memory': {}}
    emu._load_state_file(emu.store.write_checkpoint(b'state', metadata))
    assert run.pin is None and seen == [{}]
    emu.store.close()


class Game:
    """A worker's emulator as the web routes see it."""

    def __init__(self):
        self.pin = None
        self.query = None

    def call(self, function, timeout=None):
        return function()

    def goals(self, query=None):
        self.query = query
        goals = [{'key': 'hunt', 'label': 'Find Clefairy', 'tier': 'progress'}]
        return {'goals': goals, 'pin': self.pin}

    def pin_goal(self, key):
        if key != 'hunt':
            raise ValueError('Not available now')
        self.pin = {'key': key, 'label': 'Find Clefairy', 'started': False}
        return self.pin

    def unpin_goal(self):
        self.pin = None

    def status(self):
        return {'strategy': {'pin': self.pin}}


@pytest.fixture
def web(tmp_path, monkeypatch):
    from pokesim.store import Store
    monkeypatch.setattr(config, 'VIEWER_ONLY', False)
    store = Store(tmp_path)
    game = Game()
    with TestClient(create_app(game, store)) as client:
        yield client, game
    store.close()


def test_web_lists_goals_and_pins_and_unpins(web):
    client, game = web
    listing = client.get('/api/goals').json()
    assert listing == {'goals': [{'key': 'hunt', 'label': 'Find Clefairy', 'tier': 'progress'}], 'pin': None}
    response = client.post('/api/control', json={'action': 'pin_goal', 'value': 'hunt'})
    assert response.status_code == 200
    assert response.json() == {'ok': True, 'pin': {'key': 'hunt', 'label': 'Find Clefairy', 'started': False}}
    assert client.get('/api/state').json()['strategy']['pin']['label'] == 'Find Clefairy'
    assert client.get('/api/goals').json()['pin']['key'] == 'hunt'
    assert client.post('/api/control', json={'action': 'unpin_goal'}).json()['ok'] is True
    assert client.get('/api/state').json()['strategy']['pin'] is None
    assert game.query is None
    client.get('/api/goals', params={'q': '  Clefairy '})
    assert game.query == 'Clefairy'


def test_web_refuses_an_unknown_or_missing_key_with_a_reason(web):
    client, game = web
    response = client.post('/api/control', json={'action': 'pin_goal', 'value': 'gone'})
    assert response.status_code == 409 and response.json()['detail'] == 'Not available now'
    response = client.post('/api/control', json={'action': 'pin_goal', 'value': ' '})
    assert response.status_code == 400 and response.json()['detail'] == 'Choose a goal from the list'
    assert game.pin is None


@pytest.mark.parametrize('error', [TimeoutError(), RuntimeError('The adventure is stopped')])
def test_web_answers_a_busy_or_stopped_game_with_a_reason(web, error):
    client, game = web

    def busy(*args, **kwargs):
        raise error
    game.call = game.still_frame = busy
    for body in ({'action': 'pin_goal', 'value': 'hunt'}, {'action': 'unpin_goal'}):
        response = client.post('/api/control', json=body)
        assert response.status_code == 409 and response.json()['detail']
    response = client.get('/frame.jpg')
    assert response.status_code == 503 and response.json()['detail']


def test_web_view_only_cannot_read_or_set_goals(web, monkeypatch):
    client, game = web
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    assert client.get('/api/goals').status_code == 403
    assert client.post('/api/control', json={'action': 'pin_goal', 'value': 'hunt'}).status_code == 403
    assert game.pin is None
