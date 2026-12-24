"""An open menu or a talk keeps the journey goal it began under, except where a Pokémon could be lost.

The plan used to be asked on every menu and talk step. A release or an in-game trade cannot be undone, so
those still ask it on every step until the Pokémon is gone, the step that presses YES included.
"""
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2.menus import Release, Use
from pokesim.gen2.policy import Goal, Policy
from pokesim.invariants import Invariants
from pokesim.runtime.policy import PolicyContext
from pokecore.textmatch import ScreenText
from tests.test_gen2_battle_start import Cartridge, policy_on_route
from tests.test_gen2_robustness import screen_memory
from tests.test_gen2_train_with_party import sleeper_walk

HEAL = Goal('heal', 'Restore the team at a Pokémon Center', 'VIOLET_POKECENTER_1F', 3, 3, 'up')
SPARE = dict(species=141, trainer_id=4321, dvs=(3, 4, 5, 6, 7))
MAP = [' ' * 20] * 18
QUESTION = [*[' ' * 20] * 7, *['              ┌────┐', '              │▶YES│', '              │ NO │', '              └────┘'],
            ' ' * 20, '┌──────────────────┐', '│Release   ?       │', *['│                  │'] * 3, '└──────────────────┘']
TRADE_QUESTION = [*QUESTION[:12], *['┌──────────────────┐', '│                  │', '│Want to trade it  │', '│                  │',
                                    '│for my ONIX?      │', '└──────────────────┘']]


class Presser:
    """A menu machine that answers every screen with A, so it says YES to a question."""

    def step(self, memory, ui=None):
        return 'a'


def show(snapshot, rows):
    snapshot.tiles, snapshot.text = tuple(rows), ScreenText('\n'.join(rows))


def step(policy, snapshot, memory):
    return policy.step(PolicyContext(snapshot, policy.clock, memory))[0]


def releasing(data, monkeypatch, protect_at):
    """A policy with a release open on its YES or NO question, and a plan whose ``protect_at``-th ask from
    now protects the spare."""
    from pokesim.gen2 import release
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    snapshot.stored, snapshot.active_box = (SimpleNamespace(box=2, position=7, egg=False, **SPARE),), 2
    asks = []

    def journey(snapshot, mem):
        asks.append(1)
        return Goal('collection_wait', 'Wait', 'SILVER_CAVE_ROOM_2', 7, 7)
    policy.journey = journey
    monkeypatch.setattr(release, 'may_release', lambda *args: len(asks) < protect_at)
    policy.menu = Release(2, 7, [141, 4321, [3, 4, 5, 6, 7]])
    policy.menu.machine = Presser()
    show(snapshot, QUESTION)
    return policy, snapshot, asks


def test_a_pokemon_protected_after_the_release_menu_opened_is_not_released(data, monkeypatch):
    policy, snapshot, asks = releasing(data, monkeypatch, protect_at=3)
    question = screen_memory(QUESTION, data.game)
    # The first two steps release as planned. The third ask protects the spare, on the step that would say YES.
    assert [step(policy, snapshot, question).button for _ in range(4)] == ['a', 'a', 'b', 'b']
    assert policy.blocked[policy.task_key(Release(2, 7))] > policy.clock
    # B closes the menus and the task ends, with nothing released.
    show(snapshot, MAP)
    overworld = screen_memory(MAP, data.game)
    assert [step(policy, snapshot, overworld).button for _ in range(2)] == [None, None]
    assert policy.menu is None


def test_a_release_asks_the_plan_on_every_step_until_the_pokemon_is_gone(data, monkeypatch):
    policy, snapshot, asks = releasing(data, monkeypatch, protect_at=100)
    question = screen_memory(QUESTION, data.game)
    for _ in range(3):
        step(policy, snapshot, question)
    assert len(asks) == 3
    # The rest of the text runs to its end under the kept goal, and the rule is not asked about an empty slot.
    snapshot.stored = ()
    assert [step(policy, snapshot, question).button for _ in range(2)] == ['a', 'a']
    assert len(asks) == 3


def test_a_pokemon_protected_while_the_trade_asks_is_not_handed_over(data, monkeypatch):
    from pokesim.gen2.npc_trades import Trade
    from tests.test_gen2_npc_trades import KYLE, mon
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    partner = mon(69, dvs=(8, 5, 6, 7, 8))
    snapshot.party, snapshot.stored, snapshot.active_box = (mon(155), partner), (), 0
    show(snapshot, TRADE_QUESTION)
    policy.collection['npc_trade'] = KYLE.index
    asks = []

    def journey(snapshot, mem):
        asks.append(1)
        if len(asks) == 3:
            policy.collection['breeding'] = {'parents': [[partner.trainer_id, list(partner.dvs)]]}
        return Goal('collection_wait', 'Wait', 'SILVER_CAVE_ROOM_2', 7, 7)
    policy.journey = journey
    policy.menu = Trade(1, KYLE.index)
    question = screen_memory(TRADE_QUESTION, data.game)
    assert [step(policy, snapshot, question).button for _ in range(4)] == ['a', 'a', 'b', 'b']


@pytest.mark.parametrize('protected', [False, True])
def test_a_trade_preparation_asks_the_plan_before_each_press_of_its_release(data, monkeypatch, protected):
    from pokesim.gen2 import preparation, release
    from pokesim.play_clock import PlayClock
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    policy.in_league = lambda snapshot: False
    policy.nav.collision = lambda *args: None
    policy.nav.regions.observe = lambda *args: None
    snapshot.stored, snapshot.active_box = (SimpleNamespace(box=2, position=7, egg=False, **SPARE),), 2
    snapshot.box_counts = (20,) * 14
    show(snapshot, QUESTION)
    asks = []

    def journey(snapshot, mem):
        asks.append(1)
        policy.menu = object()
    policy.journey = journey
    monkeypatch.setattr(release, 'may_release', lambda *args: not (protected and len(asks) >= 2))
    emu = SimpleNamespace(policy=policy, data=data, pb=SimpleNamespace(memory=screen_memory(QUESTION, data.game)),
                          frame=10, play_clock=PlayClock())
    monkeypatch.setattr(preparation, 'stack_pointer', lambda pb: 0xDFF0)
    prep = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    prep.menu = Release(2, 7, [141, 4321, [3, 4, 5, 6, 7]])
    prep.menu.machine = Presser()
    presses = [prep.advance(snapshot).button for _ in range(3)]
    assert presses == (['a', 'b', 'b'] if protected else ['a', 'a', 'a'])
    # Once it backs out nothing can be lost, so the plan is not asked again.
    assert len(asks) == (2 if protected else 3)
    assert policy.menu is None


def talking(data, monkeypatch):
    """A policy one step into its journey, now facing a textbox that no answer closes."""
    policy, snapshot, _, planned = policy_on_route(data, monkeypatch)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    policy.unknown_yes_no = lambda snapshot: None
    policy.pick = policy.goal = Goal('collection_hunt', 'Hunt', 'SILVER_CAVE_ROOM_2', 8, 7)
    snapshot.script_running, snapshot.map_name = 255, 'Silver Cave'
    return policy, snapshot, planned, Cartridge(data, wScriptRunning=255, wMapWidth=20)


def test_a_talk_keeps_the_goal_it_began_under(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    began = policy.goal
    for _ in range(5):
        step(policy, snapshot, memory)
    assert policy.goal is began and planned == []


def test_a_heal_still_takes_over_a_talk_and_the_goal_under_it_stays(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    began = policy.goal
    step(policy, snapshot, memory)
    policy.heal.offer = lambda policy, snapshot: (HEAL, None)
    for _ in range(2):
        step(policy, snapshot, memory)
        assert policy.goal is HEAL and policy.pick is began
    assert planned == []


def test_a_talk_that_never_closes_still_trips_its_guard(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    buttons = [step(policy, snapshot, memory).button for _ in range(Policy.TALK_FAIL_FRAMES)]
    assert buttons[Policy.TALK_STALL_FRAMES] == 'b'
    assert policy.failure is None and planned == []
    step(policy, snapshot, memory)
    assert 'made no progress' in policy.failure


def test_a_menu_that_never_closes_still_trips_its_guard(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    snapshot.script_running = 0
    policy.menu = type('Endless', (), {'step': lambda self, snapshot, mem: 'a'})()
    for _ in range(policy.MENU_STEP_LIMIT):
        step(policy, snapshot, memory)
    assert policy.failure is None and planned == []
    step(policy, snapshot, memory)
    assert 'made no progress' in policy.failure


def hunting_rung(policy, goal):
    """A plan whose hunt rung offers ``goal``, as the collection does."""
    from pokesim.planning.arbiter import Candidate, Tier
    from pokesim.planning.decide import Offer

    def journey(snapshot, mem):
        return policy.ballot.extend([Offer('hunt', goal, Candidate(goal.key, Tier.PROGRESS, 1.0, 3000, goal='hunt'))])
    policy.journey = journey


def test_a_hunt_kept_through_a_talk_is_still_the_hunts_and_parks(data, monkeypatch):
    from pokesim.gen2.emulator import Emulator
    from tests.test_gen2_park import ZUBAT, hunting
    policy, snapshot, _, memory = talking(data, monkeypatch)
    hunt = policy.goal
    hunting_rung(policy, hunt)
    policy.on_restore()
    policy.nav.observe = lambda snapshot, interrupted=False: None
    # The talk plans once, then keeps the hunt it planned.
    for _ in range(3):
        step(policy, snapshot, memory)
        assert policy.goal is hunt
        assert policy.picked == ('hunt', hunt.key)
        assert (policy.goal_record()['kind'], policy.goal_record()['tier']) == ('hunt', 'progress')
    policy.collection['target'] = {'species': ZUBAT}
    emu, loaded, _ = hunting(policy=policy)
    policy.in_league = policy.idle = policy.waiting = policy.hopeless_battle = lambda snapshot: False
    Emulator._check_guards(emu)
    assert not loaded and emu.reloads == 0
    assert policy.goal is None


@pytest.mark.parametrize('give_up', [False, True])
def test_a_goal_set_aside_during_a_talk_does_not_come_back_at_the_next_decision(data, monkeypatch, give_up):
    from pokesim.gen2.emulator import Emulator
    from tests.test_gen2_park import ZUBAT, hunting
    policy, snapshot, _, memory = talking(data, monkeypatch)
    hunt, other = policy.goal, Goal('collection_wait', 'Wait', 'SILVER_CAVE_ROOM_2', 7, 7)
    hunting_rung(policy, hunt)
    policy.on_restore()
    policy.nav.observe = lambda snapshot, interrupted=False: None
    step(policy, snapshot, memory)
    assert policy.goal is hunt
    policy.collection['target'] = {'species': ZUBAT}
    emu, loaded, _ = hunting(policy=policy)
    policy.in_league = policy.idle = policy.waiting = policy.hopeless_battle = lambda snapshot: False
    if give_up:
        monkeypatch.setattr('pokesim.gen2.emulator.capture.keep', lambda *args: None)
        policy.ladder_rung = 'hunt'
        assert Emulator._give_up(emu, 'stuck')
    else:
        Emulator._check_guards(emu)
    assert not loaded and policy.goal is None
    # The talk is still open, and the plan offers something else now that the hunt stands down.
    hunting_rung(policy, other)
    step(policy, snapshot, memory)
    assert policy.goal is other


def test_a_hunt_kept_into_its_battle_is_still_the_hunts(data, monkeypatch):
    policy, snapshot, _, memory = talking(data, monkeypatch)
    hunting_rung(policy, policy.goal)
    policy.on_restore()
    policy.nav.observe = lambda snapshot, interrupted=False: None
    step(policy, snapshot, memory)
    snapshot.wild_pending = 55
    step(policy, snapshot, memory)
    assert policy.picked == ('hunt', 'collection_hunt')


def test_a_cast_whose_request_ended_begins_no_training_battle_with_the_egg_behind(data, monkeypatch):
    """Gold's trade request ended while the rod was out. The menu step planned again and the training walk took
    the goal over, so the bite began a training battle with the low sleeper in front and the Lucky Egg on the
    trainee behind it. The cast now ends under the hunt it began with."""
    walker, _, party, scene = sleeper_walk(data, 'egg')
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    rod = data.items['SUPER_ROD']
    fish = Goal('collection_fish', 'Fish for the request', 'SILVER_CAVE_ROOM_2', 7, 7)
    vars(snapshot).update(vars(scene), in_battle=0, party=tuple(party), items=(*scene.items, (rod, 1)))
    policy.collection['training'] = walker.collection['training']
    plan = [fish]
    policy.journey = lambda snapshot, mem: plan[-1]
    counters = Invariants(2)
    policy.pick = policy.goal = fish
    policy.menu = Use(rod)
    policy.menu.machine = Presser()
    memory = Cartridge(data, wScriptRunning=255, wMapWidth=20)
    snapshot.script_running = 255
    show(snapshot, MAP)
    step(policy, snapshot, memory)
    assert isinstance(policy.menu, Use) and counters.observe(policy, snapshot, 0) == []
    # The request ends with the line in the water, and the plan now wants the training walk.
    plan.append(walker.goal)
    step(policy, snapshot, memory)
    assert policy.goal is fish
    assert counters.observe(policy, snapshot, 100) == []
    # The bite: the first member goes out, while the trainee behind it holds the egg.
    snapshot.in_battle = 1
    assert counters.observe(policy, snapshot, 200) == []
    assert counters.eggs == 0
    # Without a cast under way the same plan starts the walk at once.
    snapshot.in_battle, snapshot.script_running, policy.menu = 0, 0, None
    policy.level_lead = lambda snapshot: None
    policy._step(snapshot, Cartridge(data, wMapWidth=20), 0)
    assert policy.goal is walker.goal


# The PC's release question as the cartridges draw it, with YES on row 12, below the rows the talk code reads.
LOW_QUESTION = [*[' ' * 20] * 10, '         │▶RELEASE │', '         │    ┌────┐', '         │ CAN│▶YES│', '         └────│    │',
                '              │ NO │', '┌─────────────└────┘', '│Release   ?       │', '└──────────────────┘']


def open_release(data, monkeypatch, protected=True):
    """A policy with a release open on Crystal's question, for a Pokémon the plan now keeps or not."""
    from pokesim.gen2.navigation import Navigator
    # A back-out rebuilds the navigator, so the class is stubbed.
    monkeypatch.setattr(Navigator, 'observe', lambda *args, **kwargs: None)
    policy, snapshot, _ = releasing(data, monkeypatch, protect_at=0 if protected else 1000)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    snapshot.script_running, snapshot.map_name = 255, 'Pokémon Center'
    show(snapshot, LOW_QUESTION)
    return policy, snapshot, screen_memory(LOW_QUESTION, data.game)


def closes(policy, snapshot, data):
    """The map shows again, and the release ends with nothing let go."""
    show(snapshot, MAP)
    snapshot.script_running = 0
    for _ in range(3):
        if policy.menu is not None:
            assert step(policy, snapshot, screen_memory(MAP, data.game)).button in (None, 'b')
    assert policy.menu is None


def test_a_release_restored_at_its_question_while_blocked_is_backed_out(data, monkeypatch):
    # The plan would let the spare go again, so only the block a veto left before the reload holds it.
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    saved = json.loads(json.dumps(policy.state_dict()))
    policy.blocked[policy.task_key(Release(2, 7))] = policy.clock + 3600
    policy.menu = None
    policy.load_state_dict(saved)
    assert isinstance(policy.menu, Release) and policy.menu.phase != 'exit'
    assert [step(policy, snapshot, question).button for _ in range(6)] == ['b'] * 6
    closes(policy, snapshot, data)


def test_a_question_that_stays_open_is_never_left_to_the_talk(data, monkeypatch):
    """The exit gave up after 40 presses, and the talk's A then answered YES at the question."""
    policy, snapshot, question = open_release(data, monkeypatch)
    # The step limit reports the menu, and the release goes on backing out.
    assert [step(policy, snapshot, question).button for _ in range(200)] == ['b'] * 200
    closes(policy, snapshot, data)


def test_a_preparation_drops_a_spare_the_plan_keeps_from_its_choice(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch)
    emu = preparing(data, monkeypatch, policy, snapshot, question)
    emu.preparation.menu, emu.preparation.claimed, policy.menu = policy.menu, True, None
    policy.sp = 0xDFF0
    asked = []
    policy.trade_spare = lambda snapshot, protect, wished, refused: asked.append(list(refused))
    assert emu.preparation.step(snapshot).button == 'b'
    # The refusal names the Pokémon, so whoever moves up into its place may still go.
    assert policy.allowed(Release(2, 7), snapshot)
    with pytest.raises(ValueError, match='Every PC box is full'):
        emu.preparation.make_room(snapshot)
    assert asked == [[[141, 4321, [3, 4, 5, 6, 7]]]]


@pytest.mark.parametrize('rows', [QUESTION, LOW_QUESTION, TRADE_QUESTION], ids=['high', 'low', 'trade'])
def test_a_question_no_task_owns_never_gets_a_yes(data, monkeypatch, rows):
    """However often it comes back, and with a rescue or another task under way."""
    from pokesim.gen2.menus import ChangeBox
    policy, snapshot, _ = open_release(data, monkeypatch, protected=False)
    show(snapshot, rows)
    question = screen_memory(rows, data.game)
    policy.menu = None
    assert [step(policy, snapshot, question).button for _ in range(4 * policy.NO_LIMIT)] == ['b'] * (4 * policy.NO_LIMIT)
    assert policy.backing_out and not policy.refusals
    policy.recover(3)
    assert step(policy, snapshot, question).button == 'b'
    policy.menu = ChangeBox(3)
    policy.menu.machine = Presser()
    assert step(policy, snapshot, question).button == 'b'


def test_a_question_open_at_a_resume_is_declined(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    policy.menu = None
    policy.on_restore()
    assert step(policy, snapshot, question).button == 'b'


def test_a_save_taken_during_a_preparations_release_is_harmless(data, monkeypatch):
    """The journal and the autosave keep the policy's menu alone, so a load finds the question with no task."""
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    policy.menu.machine = Presser()
    emu = preparing(data, monkeypatch, policy, snapshot, question)
    emu.preparation.menu, emu.preparation.claimed, policy.menu = policy.menu, True, None
    assert emu.preparation.step(snapshot).button == 'a'
    policy.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    assert policy.menu is None
    assert [step(policy, snapshot, question).button for _ in range(6)] == ['b'] * 6


@pytest.mark.parametrize('rows', [QUESTION, LOW_QUESTION, TRADE_QUESTION], ids=['high', 'low', 'trade'])
def test_a_preparation_declines_a_question_it_did_not_open(data, monkeypatch, rows):
    from pokesim.gen2.menus import ChangeBox
    policy, snapshot, _ = open_release(data, monkeypatch, protected=False)
    show(snapshot, rows)
    policy.menu = None
    emu = preparing(data, monkeypatch, policy, snapshot, screen_memory(rows, data.game))
    assert [emu.preparation.step(snapshot).button for _ in range(6)] == ['b'] * 6
    emu.preparation.menu = ChangeBox(3)
    emu.preparation.menu.machine = Presser()
    assert emu.preparation.step(snapshot).button == 'b'


@pytest.mark.parametrize('text', ['Release', 'care to trade it?', 'Want to trade phone numbers?', 'Would you like to trade?',
                                  'Trade ABRA for ONIX?', 'RELEASE', 'Released   .'])
def test_only_the_questions_that_give_a_pokemon_up_are_recognised(text):
    from pokesim.gen2.menus import asks_to_give_up
    rows = [*MAP[:12], '┌──────────────────┐', '│                  │', '│                  │', '│                  │',
            '│' + text.ljust(18)[:18] + '│', '└──────────────────┘']
    if len(text) > 18:
        rows[14], rows[16] = '│' + text[:18] + '│', '│' + text[18:].ljust(18) + '│'
    # The first word alone already counts, while the rest of the question is still being printed.
    assert (asks_to_give_up(None, SimpleNamespace(tiles=rows))) is (text == 'Release')


def test_a_release_that_reaches_the_refusal_limit_is_backed_out(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch)
    policy.refused_in_row = policy.REFUSAL_LIMIT
    assert [step(policy, snapshot, question).button for _ in range(8)] == ['b'] * 8
    assert 'values keep' in policy.take_failure()
    closes(policy, snapshot, data)


def test_a_release_that_reaches_the_step_limit_is_backed_out(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    assert step(policy, snapshot, question).button == 'a'
    policy.menu_steps = policy.MENU_STEP_LIMIT
    assert [step(policy, snapshot, question).button for _ in range(8)] == ['b'] * 8
    assert 'made no progress' in policy.take_failure()
    closes(policy, snapshot, data)


@pytest.mark.parametrize('level', [1, 2, 3])
def test_a_rescue_presses_only_b_while_a_release_is_open(data, monkeypatch, level):
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    step(policy, snapshot, question)
    policy.recover(level)
    assert [step(policy, snapshot, question).button for _ in range(26)] == ['b'] * 26
    closes(policy, snapshot, data)


def test_a_plan_asked_at_the_question_cannot_replace_the_release(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch)
    release, plan = policy.menu, policy.journey

    def journey(snapshot, mem):
        policy.menu = object()
        return plan(snapshot, mem)
    policy.journey = journey
    assert step(policy, snapshot, question).button == 'b'
    assert policy.menu is release


def test_a_trade_backs_out_until_its_talk_is_closed(data, monkeypatch):
    from pokesim.gen2.npc_trades import Trade
    from tests.test_gen2_npc_trades import KYLE, mon
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    snapshot.party, snapshot.stored, snapshot.active_box = (mon(155), mon(69)), (), 0
    snapshot.script_running, snapshot.map_name = 255, 'Violet City'
    show(snapshot, TRADE_QUESTION)
    question = screen_memory(TRADE_QUESTION, data.game)
    policy.menu = Trade(1, KYLE.index)
    policy.menu.back_out()
    assert [step(policy, snapshot, question).button for _ in range(200)] == ['b'] * 200
    closes(policy, snapshot, data)


def preparing(data, monkeypatch, policy, snapshot, question):
    """A Cable Club preparation that has not taken its first step."""
    from pokesim.gen2 import preparation
    from pokesim.play_clock import PlayClock
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    monkeypatch.setattr(preparation, 'stack_pointer', lambda pb: 0xDFF0)
    policy.in_league = lambda snapshot: False
    policy.nav.collision = lambda *args: None
    policy.nav.regions.observe = lambda *args: None
    snapshot.box_counts = (20,) * 14
    emu = SimpleNamespace(policy=policy, data=data, pb=SimpleNamespace(memory=question), frame=10, play_clock=PlayClock(),
                          store=SimpleNamespace(set=lambda *args: None, trade_preferences=dict), input_epoch=0)
    emu.preparation = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    return emu


def test_a_trade_preparation_backs_a_leftover_release_out_first(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    policy.menu.machine = Presser()
    emu = preparing(data, monkeypatch, policy, snapshot, question)
    assert [emu.preparation.step(snapshot).button for _ in range(6)] == ['b'] * 6
    assert 'released' not in emu.preparation.state


def test_a_trade_preparation_that_fails_hands_its_open_release_back_closing(data, monkeypatch):
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    emu = preparing(data, monkeypatch, policy, snapshot, question)
    preparation, preparation.claimed = emu.preparation, True
    preparation.menu, policy.menu = policy.menu, None
    # Past its deadline, a preparation gives the adventure back.
    emu.frame = 10 ** 9
    assert preparation.step(snapshot).button is None and emu.preparation is None
    assert [step(policy, snapshot, question).button for _ in range(6)] == ['b'] * 6
    closes(policy, snapshot, data)


def test_the_plan_a_preparation_asks_leaves_no_trace(data, monkeypatch):
    from pokesim.gen2 import item_sources
    from pokesim.gen2.standdown import monitor
    policy, snapshot, question = open_release(data, monkeypatch, protected=False)
    emu = preparing(data, monkeypatch, policy, snapshot, question)
    emu.preparation.menu, emu.preparation.claimed, policy.menu = policy.menu, True, None
    policy.story_stood_down = policy.storage_pick = None

    def journey(snapshot, mem):
        # One more ask than the wait allows stands it down, as the phone rung does.
        if item_sources._waited(policy, 'FIRE_STONE'):
            monitor(policy).stand_down('phone:FIRE_STONE', policy.clock)
        policy.completed['seen'] = 1
        policy.heal.map = policy.storage_pick = 7
        policy.visit_team.errand((1, (1, 2, 3, 4)))
        policy.story_stood_down = policy.goal
        policy.rng.random()
    policy.journey = journey

    def traces():
        return (policy.collection.get('phone_waits'), {name: dict(table) for name, table in policy.monitor_tables.items() if table},
                dict(policy.completed), policy.heal.map, policy.storage_pick, policy.story_stood_down, policy.rng.getstate(),
                policy.menu, policy.visit_team.errands)
    before = traces()
    monkeypatch.setattr(item_sources, 'WAIT_DECISIONS', 2)
    for _ in range(5):
        assert emu.preparation.step(snapshot).button == 'a'
    assert traces() == before


def test_a_load_into_a_starting_battle_forgets_the_goal_from_before_it(data, monkeypatch):
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    step(policy, snapshot, memory)
    policy.on_restore()
    assert (policy.goal, policy.goal_offer, policy.picked, policy.under, policy.trip.goal) == (None,) * 5
    policy.nav.observe = lambda snapshot, interrupted=False: None
    snapshot.wild_pending = 55
    step(policy, snapshot, memory)
    assert planned == [10] and policy.goal.key == 'collection_wait'


def test_backing_out_in_place_keeps_the_goal(data, monkeypatch):
    policy, snapshot, _, memory = talking(data, monkeypatch)
    began = policy.goal
    policy.recover()
    assert policy.goal is began


def test_a_reload_into_a_menu_plans_afresh(data, monkeypatch):
    from pokesim.gen2.menus import Use
    policy, snapshot, planned, memory = talking(data, monkeypatch)
    policy.menu = Use(18)
    policy.ladder_pick = 'gifts:gift_hm05'
    policy.load_state_dict(json.loads(json.dumps(policy.state_dict())))
    assert isinstance(policy.menu, Use) and policy.goal is None
    # The gifts rung reads the last pick as a walk under way, so a load forgets it with the goal.
    assert policy.ladder_pick is None
    policy.nav.observe = lambda snapshot, interrupted=False: None
    step(policy, snapshot, memory)
    assert planned == [10]
