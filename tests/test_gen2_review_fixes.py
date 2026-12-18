"""Pre-beta review fixes: a restarted run watches itself again, and broken saves never end a run."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pokesim.gen2.policy import Goal
from pokesim.runtime.policy import PolicyContext
from pokesim.runtime.supervision import REFUSED_SHORTCUT
from pokesim.stalls import StallWatch
from pokesim.store import Store


@pytest.fixture
def gen2_emu(tmp_path, monkeypatch):
    from pokesim.gen2 import emulator as module
    monkeypatch.setattr(module, 'Policy', lambda *args, **kwargs: SimpleNamespace(trade_preferences=None))
    emu = module.Emulator.__new__(module.Emulator)
    emu.store = Store(tmp_path)
    emu.data = None
    emu.pb = Mock()
    emu._boot = Mock(return_value=Mock())
    emu._sync_clock = Mock()
    emu._autosave = Mock()
    emu.tracker, emu.steps = Mock(), Mock()
    emu.statistics = SimpleNamespace(previous=None, records=Mock(), flush=Mock())
    emu.snapshot = None
    emu.policy = Mock()
    emu.paused = emu.manual_mode = False
    yield emu
    emu.store.close()


def test_restart_clears_the_old_runs_watch_and_bests(gen2_emu):
    """The new run starts at frame 0, so the old frames and bests kept guards off and the run stalled."""
    from pokesim.runtime.achievement import BEST_KEY
    from pokesim.runtime.supervision import KEY, STALL_RELOADS, Supervisor
    emu = gen2_emu
    emu.frame = 500000
    emu.last_reload_frame = emu._reward_check_frame = emu.guard_frame = 499000
    emu.supervisor = Supervisor(emu.store)
    emu.supervisor.progressed(SimpleNamespace(badges=255, event_flags=b'\xff', owned={1, 2},
                                              party=[SimpleNamespace(trainer_id=1, dvs=(), species=7, experience=400000,
                                                                     egg=False)]), 40, 3)
    assert emu.store.get(BEST_KEY)
    emu.supervisor.reloads, emu.supervisor.exhausted = STALL_RELOADS + 5, True
    emu.supervisor._save()
    emu.stall = StallWatch()
    emu.stall.progress(400000, 0.0)
    emu.stall.alerted = 1.0
    # A restart keeps the old game first, and without that save it does not run.
    emu._state_bytes = Mock(return_value=b'now')
    emu._manifest = Mock(return_value={'policy_state': {}, 'run_memory': {}})
    emu._handle_command('restart', None)
    assert emu.frame == 0 and emu.last_reload_frame == 0
    assert emu._reward_check_frame == 0 and emu.guard_frame == 0
    achievements = emu.supervisor.achievements
    assert achievements.bests is None and achievements.trained == {} and achievements.eggs == {}
    assert emu.store.get(BEST_KEY) is None
    assert not emu.supervisor.stalled and emu.supervisor.reloads == 0 and emu.store.get(KEY) is None
    assert emu.stall.frame is None and emu.stall.alerted is None


def test_journal_saves_are_compressed_and_keep_their_manifest(gen2_emu):
    """Uncompressed, these were about 200 KB each and filled 8.6 GB of a live library."""
    from pokesim.checkpoints import GZIP_MAGIC, open_state
    from pokesim.events import Event
    from test_events import snap
    emu = gen2_emu
    raw = b'\x01' + bytes(200_000)
    emu._shot_png, emu._state_bytes = Mock(return_value=None), Mock(return_value=raw)
    emu._manifest = Mock(return_value={'generation': 2, 'policy_state': {}, 'run_memory': {}})
    emu.ntfy = None
    emu._event(Event('catch', 'Caught Sentret', ''), snap())
    path = emu.store.states / emu.store.events()[0]['state']
    assert path.read_bytes()[:2] == GZIP_MAGIC and path.stat().st_size < 2_000
    assert emu.store.checkpoint_metadata(path)['generation'] == 2
    with open_state(path) as source:
        assert source.read() == raw


def test_a_new_holder_of_the_controls_never_runs_queued_presses(gen2_emu):
    """Gen 1 already drops them. Gen 2 kept them, so the next holder ran the last holder's presses."""
    import queue
    emu = gen2_emu
    emu.manual = queue.Queue(maxsize=16)
    emu.manual.put('old press')
    emu._handle_command('take_control', None)
    assert emu.manual_mode and emu.manual.empty()


@pytest.mark.parametrize('command,kept', [('load_state', 'before-load.state'), ('restart', 'before-restart.state')])
def test_a_gen2_rewind_or_restart_first_keeps_the_game_it_replaces(gen2_emu, command, kept):
    emu = gen2_emu
    (emu.store.states / 'chosen.state').write_bytes(b'chosen')
    emu._state_bytes = Mock(return_value=b'before')
    emu._manifest = Mock(return_value={'frame': 900})
    emu._load_state_file = Mock()
    emu._handle_command(command, 'chosen.state')
    assert (emu.store.states / kept).read_bytes() == b'before'


def test_undoing_a_gen2_rewind_loads_the_game_from_before_it(gen2_emu):
    emu = gen2_emu
    (emu.store.states / 'before-load.state').write_bytes(b'past')
    emu._state_bytes = Mock(return_value=b'present')
    emu._manifest = Mock(return_value={'frame': 900})
    loaded = []
    emu._load_state_file = lambda path: loaded.append(path.read_bytes())
    emu._handle_command('load_state', 'before-load.state')
    assert loaded == [b'past']
    assert (emu.store.states / 'before-load.state').read_bytes() == b'present'
    assert {path.name for path in emu.store.states.iterdir()} == {'before-load.state', 'before-load.json'}


@pytest.mark.parametrize('error', [ValueError('refused'), OSError('unreadable'), EOFError('truncated')])
def test_a_broken_rewind_never_ends_the_run(gen2_emu, error):
    emu = gen2_emu
    (emu.store.states / 'event-1.state').write_bytes(b'x')
    emu._load_state_file = Mock(side_effect=error)
    assert emu._handle_command('load_state', 'event-1.state') is True


def test_a_truncated_autosave_falls_back_to_an_older_one(gen2_emu, monkeypatch):
    emu = gen2_emu
    older, newer = emu.store.states / 'auto-1.state', emu.store.states / 'auto-2.state'
    loaded = []

    def load(path):
        if path == newer:
            raise EOFError('truncated')
        loaded.append(path)
    emu._load_state_file = load
    emu.store.autosaves = lambda: [older, newer]
    monkeypatch.setattr('pokesim.rewards.initialize', lambda *args: None)
    emu.snapshot = None
    emu._clear_stale_hold = Mock(side_effect=StopIteration)
    with pytest.raises(StopIteration):
        emu.start()
    assert loaded == [older]


def contest_case(monkeypatch, day=2, flags=0, decisions=100, started=0):
    from pokesim.gen2 import contest
    values = {'wCurDay': day, 'wDailyFlags1': flags, 'wStatusFlags2': 0}
    monkeypatch.setattr(contest, 'Memory', lambda memory, data: SimpleNamespace(byte=lambda name: values.get(name, 0)))
    data = SimpleNamespace(maps={1: {'constant': 'ROUTE_35'}})
    policy = SimpleNamespace(memory=None, data=data, decisions=decisions, clock=decisions, monitor_tables={},
                             collection={'contest': {'entered': False, 'started': started}})
    snapshot = SimpleNamespace(map=1, x=5, y=5)
    return contest, policy, snapshot


def goal(*args, **kwargs):
    return SimpleNamespace(key=args[0])


def test_contest_entry_continues_on_a_contest_day(monkeypatch):
    contest, policy, snapshot = contest_case(monkeypatch)
    assert contest.journey(policy, snapshot, goal).key == 'contest_enter'


@pytest.mark.parametrize('change', [{'day': 3}, {'flags': 2}])
def test_contest_entry_is_dropped_once_the_contest_is_closed(monkeypatch, change):
    """Midnight passing on the walk, or today's contest already run, once sent the run to the gate forever."""
    contest, policy, snapshot = contest_case(monkeypatch, **change)
    assert contest.journey(policy, snapshot, goal) is None
    assert 'contest' not in policy.collection


def test_contest_entry_that_never_reaches_the_gate_stands_down(monkeypatch):
    from pokesim.gen2.standdown import standing_down
    contest, policy, snapshot = contest_case(monkeypatch, decisions=6000)
    assert contest.journey(policy, snapshot, goal) is None
    assert 'contest' not in policy.collection and standing_down(policy, contest.CONTEST_KEY)


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    import os
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def rock_case(data, party, items=()):
    flags = {'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_GOT_TM08_ROCK_SMASH'}
    policy = SimpleNamespace(data=data, collection={}, monitor_tables={}, returned=set(), decisions=1000, clock=1000,
                             nav=SimpleNamespace(regions=SimpleNamespace(cleared_rocks={})),
                             person=lambda snapshot, key, label, map_name, *args: Goal(key, label, map_name, 0, 0))
    # Celebi is registered, so Crystal's GS Ball errand comes after the rock.
    snapshot = SimpleNamespace(owned={251}, can_catch=True, items=tuple(items), event=lambda name: name in flags,
                               map=data.map_ids['NEW_BARK_TOWN'], party=party, stored=[], roamers=())
    return policy, snapshot


def party_mon(species, moves=(33, 0, 0, 0)):
    return SimpleNamespace(species=species, moves=moves, egg=False)


def test_burned_tower_rock_needs_someone_who_can_smash_it(real_data):
    """With TM08 used up and no one knowing Rock Smash, the run once waited at the rock forever."""
    from pokesim.gen2 import quests
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import standing_down
    tm = (real_data.items['TM_ROCK_SMASH'], 1)
    policy, snapshot = rock_case(real_data, [party_mon(74)], [tm])
    if real_data.game == 'crystal':
        # Crystal wakes the beasts during the story, so there is no rock to clear.
        assert quests.legends(policy, snapshot, Goal).key == 'pewter_wing'
        assert not standing_down(policy, quests.RELEASE_ROCK_KEY)
        return
    assert quests.legends(policy, snapshot, Goal).key == 'collection_release_rock'
    policy, snapshot = rock_case(real_data, [party_mon(74, (249, 0, 0, 0))])
    assert quests.legends(policy, snapshot, Goal).key == 'collection_release_rock'
    for party, items in [([party_mon(74)], ()), ([party_mon(129)], [tm])]:
        policy, snapshot = rock_case(real_data, party, items)
        assert quests.legends(policy, snapshot, Goal).key == 'pewter_wing'
        assert standing_down(policy, quests.RELEASE_ROCK_KEY)


def test_arriving_at_the_rock_without_rock_smash_stands_down(real_data):
    from pokesim.gen2 import quests
    from pokesim.gen2.standdown import standing_down
    policy, snapshot = rock_case(real_data, [party_mon(74)])
    policy.goal, policy.menu = SimpleNamespace(key='collection_release_rock'), None
    assert quests.arrive(policy, snapshot) == 'b'
    assert policy.menu is None and standing_down(policy, quests.RELEASE_ROCK_KEY)


def menu_run(**fields):
    """A run that refuses tasks by the policy's own rule (MenuPart.allowed), with no stack pointer."""
    from pokesim.gen2.policy.menus import MenuPart
    run = type('Run', (MenuPart,), {})()
    run.__dict__.update(blocked={}, clock=1000, sp=None, menu=None, collection={}, monitor_tables={}, **fields)
    return run


@pytest.mark.parametrize('key', ['collection_release_rock', 'collection_stone_pc', 'collection_gift_room'])
def test_a_quest_arrival_never_sets_a_task_the_game_refuses(key):
    """The quest arrivals set their PC or field task without asking allowed(), so the game was asked again
    at once, or Bill's PC list met a nickname that stops it."""
    from pokesim.gen2 import quests
    from pokesim.gen2.menus import FieldMove, Storage
    from pokesim.gen2.standdown import standing_down

    def mon(species, moves=(33, 0, 0, 0), box=None, position=0, nick=b'\x80\x50'):
        return SimpleNamespace(species=species, moves=moves, egg=False, held_item=0, level=20, box=box,
                               position=position, nick_bytes=nick, trainer_id=1, dvs=(species % 16,) * 5)
    run = menu_run(goal=SimpleNamespace(key=key), data=SimpleNamespace(items={'EXP_SHARE': 57}))
    run.collection['stone_show'] = [108, 'EVENT_GOT_EVERSTONE_FROM_BILLS_GRANDPA']
    snapshot = SimpleNamespace(party=[mon(74, (249, 0, 0, 0)), mon(16)], stored=[mon(108, box=0, position=3)],
                               active_box=0, box_counts=(5,) * 14, event=lambda flag: False)
    if key == 'collection_release_rock':
        task, waits = FieldMove(0, 'ROCK SMASH'), quests.RELEASE_ROCK_KEY
        run.blocked[task.key()] = run.clock + 100
    elif key == 'collection_stone_pc':
        # A traded Rattata's nickname holds a text command, so the PC list may stop before Lickitung.
        task, waits = Storage('WITHDRAW', 3, 2), quests.gift_key('collection_stone_show', 'BILLS_HOUSE')
        snapshot.stored.append(mon(19, box=0, position=4, nick=b'\x49\x50'))
    else:
        task, waits = Storage('DEPOSIT', 1, 2), None
        run.blocked[task.key()] = run.clock + 100
    assert quests.arrive(run, snapshot) == 'b'
    assert run.menu is None
    assert waits is None or standing_down(run, waits)
    # Once the game takes the task again, the arrival sets it.
    run.blocked, snapshot.stored = {}, snapshot.stored[:1]
    assert quests.arrive(run, snapshot) in {'a', 'wait'} and run.menu == task


class Zeros:
    """Work RAM that reads as all zeros."""

    def __getitem__(self, key):
        window = key[1] if isinstance(key, tuple) else key
        return [0] * (window.stop - window.start)


ZEROS = Zeros()


class Onward(Exception):
    """Raised once the policy walks past the teaching checks."""


@pytest.fixture
def teaching_policy(real_data, monkeypatch):
    from pokesim.gen2 import contest, ruins, tower
    from pokesim.gen2 import policy as module
    from pokesim.gen2.policy import Goal, Policy
    monkeypatch.setattr(module, 'update_world', lambda *args: None)
    for part in (ruins, contest, tower):
        monkeypatch.setattr(part, 'control', lambda *args: None)
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    policy.naming.step = lambda snapshot, mem: None
    policy.journey = lambda snapshot, mem: Goal('explore', 'Explore', 'NEW_BARK_TOWN', 1, 1)
    policy.release_goal = lambda snapshot, mem, releasing=False: None
    policy.level_lead = lambda snapshot: None
    policy.nav.observe = lambda snapshot, interrupted=False: None
    # Zeroed RAM has no map width, which reads as a cartridge back at its opening.
    policy.unloaded = lambda snapshot: False

    def onward(snapshot):
        raise Onward
    policy.in_league = onward
    return policy


def teaching_snapshot(data, lead, *, events=(), items=(), badges=0):
    return SimpleNamespace(started=True, valid=True, in_battle=0, hall_of_fame_count=0, map=data.map_ids['NEW_BARK_TOWN'],
                           tiles=(' ' * 20,) * 18, text='', party=(lead,), event=lambda name: name in events,
                           items=tuple(items), badges=badges, frame=1000, box_counts=(0,) * 14, script_running=0)


def test_a_refused_hm_lesson_is_not_asked_for_again_at_once(teaching_policy, real_data):
    from pokesim.gen2.menus import Teach
    policy = teaching_policy
    lead = SimpleNamespace(species=155, egg=False, moves=(33, 43, 0, 0))
    snapshot = teaching_snapshot(real_data, lead, events={'EVENT_GOT_HM01_CUT'})
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu == Teach(15, 0)
    policy.menu = None
    policy.blocked[policy.task_key(Teach(15, 0))] = REFUSED_SHORTCUT.until(policy.clock)
    with pytest.raises(Onward):
        policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu is None


def test_flash_never_takes_a_battle_slot_from_the_ace(teaching_policy, real_data):
    from pokesim.gen2.menus import Teach
    policy = teaching_policy
    ace = SimpleNamespace(species=152, egg=False, level=12, moves=(33, 45, 75, 115))
    togepi = SimpleNamespace(species=175, egg=False, level=5, moves=(45, 204, 0, 0))
    assert all(148 in real_data.species[mon.species]['machines'] for mon in (ace, togepi))
    snapshot = teaching_snapshot(real_data, ace, events={'EVENT_GOT_HM05_FLASH'}, badges=1)
    # The ace is the only member that can learn Flash, so no one learns it yet.
    with pytest.raises(Onward):
        policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu is None
    snapshot.party = (ace, togepi)
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu == Teach(148, 1)


def test_hm05_is_taught_before_the_walk_into_a_dark_cave(teaching_policy, real_data):
    from pokesim.gen2.menus import FieldMove, Teach
    policy = teaching_policy
    policy.journey = lambda snapshot, mem: Goal('legend_trip', 'Walk into Silver Cave', 'SILVER_CAVE_ROOM_1', 1, 1)
    ace = SimpleNamespace(species=181, egg=False, level=70, moves=(85, 87, 9, 86))
    natu = SimpleNamespace(species=177, egg=False, level=30, moves=(64, 43, 101, 0))
    # Both can learn Flash, and the ace keeps its battle moves.
    assert all(148 in real_data.species[mon.species]['machines'] for mon in (ace, natu))
    snapshot = teaching_snapshot(real_data, ace, events={'EVENT_GOT_HM05_FLASH'}, badges=255)
    snapshot.party, snapshot.hall_of_fame_count = (ace, natu), 1
    snapshot.map = real_data.map_ids['SILVER_CAVE_OUTSIDE']
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu == Teach(148, 1)
    # Once it knows Flash, it lights the cave on the way in.
    policy.menu = None
    natu.moves = (64, 43, 101, 148)
    snapshot.map, snapshot.flash = real_data.map_ids['SILVER_CAVE_ROOM_1'], False
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu == FieldMove(1, 'FLASH')


def test_hm05_never_takes_the_place_of_a_field_move(teaching_policy, real_data):
    from pokesim.gen2.menus import Teach
    policy = teaching_policy
    ace = SimpleNamespace(species=157, egg=False, level=70, moves=(53, 172, 89, 33))
    mew = SimpleNamespace(species=151, egg=False, level=40, moves=(15, 57, 70, 127))
    snapshot = teaching_snapshot(real_data, ace, events={'EVENT_GOT_HM05_FLASH'}, badges=255)
    snapshot.party = (ace, mew)
    assert 148 in real_data.species[151]['machines']
    # Every move Mew knows is a field move, so no one has a slot Flash may take.
    with pytest.raises(Onward):
        policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu is None
    # With one battle move among them, that move is the one forgotten.
    mew.moves = (15, 57, 94, 70)
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu == Teach(148, 1)
    assert policy.menu.build(SimpleNamespace(data=real_data, party=snapshot.party)).forget_move == 2


def test_hm05_with_no_member_that_can_learn_it_leaves_the_cave_dark(teaching_policy, real_data):
    policy = teaching_policy
    # The Move Deleter is open, and still nothing is deleted or fetched for Flash.
    policy.completed['ice_path'] = 1
    ace = SimpleNamespace(species=157, egg=False, level=70, moves=(53, 172, 57, 70))
    gyarados = SimpleNamespace(species=130, egg=False, level=40, moves=(44, 82, 43, 0))
    assert 148 not in real_data.species[130]['machines']
    snapshot = teaching_snapshot(real_data, ace, events={'EVENT_GOT_HM05_FLASH'}, badges=255)
    snapshot.party = (ace, gyarados)
    for _ in range(3):
        with pytest.raises(Onward):
            policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
        assert policy.menu is None and policy.goal.key == 'explore'


def test_a_refused_iron_tail_lesson_is_not_asked_for_again_at_once(teaching_policy, real_data):
    from pokesim.gen2.menus import Teach
    policy = teaching_policy
    lead = SimpleNamespace(species=25, egg=False, moves=(33, 0, 0, 0))
    snapshot = teaching_snapshot(real_data, lead, items=[(real_data.items['TM23'], 1)], badges=128)
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu == Teach(231, 0)
    policy.menu = None
    policy.blocked[policy.task_key(Teach(231, 0))] = REFUSED_SHORTCUT.until(policy.clock)
    with pytest.raises(Onward):
        policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu is None


def test_the_slot_the_move_deleter_frees_goes_to_waterfall(teaching_policy, real_data):
    """Strength was deleted to make room for Waterfall. The lesson that follows taught Strength back
    into the freed slot, so the next visit deleted it again and Waterfall was never learned."""
    from pokesim.gen2.menus import Teach
    policy = teaching_policy
    policy.completed['ice_path'] = 1
    policy.person = lambda snapshot, key, *args: Goal(key, 'Make room', 'MOVE_DELETERS_HOUSE', 1, 1)
    events = {'EVENT_GOT_HM02_FLY', 'EVENT_GOT_HM03_SURF', 'EVENT_GOT_HM04_STRENGTH',
              'EVENT_GOT_HM06_WHIRLPOOL', 'EVENT_GOT_HM07_WATERFALL'}
    dragonite = SimpleNamespace(species=149, egg=False, level=55, moves=(19, 57, 250, 0))
    assert {19, 57, 70, 127, 250} <= set(real_data.species[149]['machines'])
    snapshot = teaching_snapshot(real_data, dragonite, events=events, badges=255)
    policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert isinstance(policy.menu, Teach) and (policy.menu.move, policy.menu.slot) == (127, 0)
    # Strength is one of the moves the deleter removes, so it is no reason to delete another.
    policy.menu = None
    dragonite.moves = (19, 57, 250, 127)
    with pytest.raises(Onward):
        policy.step(PolicyContext(snapshot, policy.clock, ZEROS))
    assert policy.menu is None and not policy.goal.key.startswith('delete_hm_')


def test_a_stone_gone_before_the_evolution_drops_the_project(real_data):
    """The evolution step read the stone's count with a lookup that raised once the stone was gone."""
    from pokesim.gen2.menus import Remedy
    from pokesim.gen2.training import arrive, identity, journey
    from pokesim.gen2.policy import Goal
    gloom = SimpleNamespace(species=44, name='Gloom', level=40, experience=100000, egg=False,
                            box=None, trainer_id=1, dvs=(5,) * 5, held_item=0)
    stone = (real_data.items['SUN_STONE'], 1)
    snapshot = SimpleNamespace(party=(gloom,), stored=(), owned=set(range(1, 252)) - {182}, items=(stone,),
                               map=real_data.map_ids['GOLDENROD_CITY'], x=1, y=1)
    policy = SimpleNamespace(data=real_data, collection={}, monitor_tables={}, clock=0, menu=None)
    policy.goal = journey(policy, snapshot, SimpleNamespace(byte=lambda name: 1), Goal)
    assert policy.goal.key == 'collection_evolve_item' and policy.collection['training']['identity'] == identity(gloom)
    assert arrive(policy, snapshot) == 'wait' and isinstance(policy.menu, Remedy)
    policy.menu, snapshot.items = None, ()
    assert arrive(policy, snapshot) is None
    assert policy.menu is None and policy.collection['training'] is None


def test_npc_trade_waits_while_the_party_and_every_box_are_full(monkeypatch):
    """With nowhere to deposit a party member, fetching the boxed partner pressed B at the PC forever."""
    from pokesim.gen2 import npc_trades
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: 0)
    data = SimpleNamespace(symbols={'wTradeFlags': (0, 0)}, game='gold',
                           species={69: {'name': 'Bellsprout'}, 95: {'name': 'Onix'}})
    storage = Goal('storage', 'PC', 'VIOLET_POKECENTER_1F', 1, 1, 'up')
    policy = SimpleNamespace(data=data, collection={}, monitor_tables={}, demand={}, decisions=1, clock=1,
                             storage_goal=lambda snapshot: storage,
                             person=lambda snapshot, key, *args: SimpleNamespace(key=key))
    party = [SimpleNamespace(species=155, level=40, box=None, position=None, held_item=0, moves=[33], gender='Male', egg=False)
             for _ in range(6)]
    boxed = SimpleNamespace(species=69, level=5, box=0, position=0, held_item=0, moves=[33], gender='Male', egg=False,
                            trainer_id=1, dvs=(5, 6, 7, 8, 9))
    snapshot = SimpleNamespace(party=party, stored=[boxed], owned=set(), box_counts=(20,) * 14,
                               event=lambda flag: False)
    goal = lambda key, *args: SimpleNamespace(key=key)
    mem = SimpleNamespace(memory=object())
    assert npc_trades.journey(policy, snapshot, mem, goal) is None
    snapshot.box_counts = (20,) * 13 + (19,)
    assert npc_trades.journey(policy, snapshot, mem, goal).key == 'collection_npc_trade_pc'
