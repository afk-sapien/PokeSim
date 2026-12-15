"""Nickname and menu-word collisions, stuck recovery and trade preparation edge cases."""
import copy
import os
from collections import deque
from types import SimpleNamespace

import pytest

from battle_fakes import fight
from pokesim import config
from pokesim.gen2.data import GameData
from pokecore.gen2.screens import mask_hud, mask_roster
from pokesim.nicknames import MENU_WORDS, name_pool, validate_parts
from pokesim.play_clock import PlayClock
from pokesim.runtime.policy import PolicyContext
from pokesim.runtime.supervision import REFUSED_SHORTCUT
from pokecore.textmatch import ScreenText, has_word

# Words the Gen 2 policy, menus and Gen 1 screen classifiers search for. A mon nicknamed with
# any of them (or containing one) must never change which screen the bot thinks it sees.
KEYWORDS = (
    'CANCEL', 'QUIT', 'USE', 'TYPE', 'FIGHT', 'PACK', 'RUN', 'PKMN', 'SWITCH', 'STATS', 'SAVE', 'DEL', 'END',
    'YES', 'NO', 'ITEM', 'ABLE', 'TOSS', 'GIVE', 'TAKE', 'BUY', 'SELL', 'LEVEL', 'GEAR', 'NAME', 'GAME',
    'FORGET', 'FRESH', 'SODA', 'LEMONADE', 'RELEASED', 'HEAL', 'TECHNIQUE', 'PROTOTYPE', 'MOSQUITO',
    'TROUSERBAT', 'FIEND', 'CANCELLER', 'BALL', 'TURN OFF', 'MOVE', 'POKE',
)


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def real_data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def mon(**extra):
    base = dict(species=156, level=25, egg=False, moves=(33, 43, 52, 0), pp=(30, 30, 20, 0), hp=90, max_hp=90, status=0,
                stats=(90, 60, 50, 70, 70, 60))
    base.update(extra)
    return SimpleNamespace(**base)


def screen(rows, **extra):
    """Mimic read_snapshot: the HUD name fields are blanked before the policy sees the tilemap."""
    rows = mask_hud(tuple(row.ljust(20)[:20] for row in rows))
    base = dict(text=ScreenText('\n'.join(rows)), tiles=rows, party=[mon()], in_battle=2, enemy_species=132,
                enemy_level=10, enemy_hp=30, enemy_max_hp=30, badges=0, money=500, owned=set(), can_catch=True,
                pockets={'balls': [], 'key': []}, map=0, stored=[], items=(), event_flags=bytes(64))
    base.update(extra)
    return SimpleNamespace(**base)


def memory(**values):
    return SimpleNamespace(byte=lambda name: values.get(name, 0))


def action_of(policy, snapshot, **values):
    # A Core battle shortcut is reported by what it asks for, since the fake memory has no RAM to drive it.
    policy.battle_task = lambda task, snapshot, mem: SimpleNamespace(button=task.key(), hold=0, gap=0)
    action = fight(policy, snapshot, memory(**values))
    return action.button, action.hold, action.gap


# Battle HUD layouts captured from the Crystal ROM, with the nickname slot left open.
def fight_menu(nick):
    return [' DITTO       グゾ ボ ご ', '     ぃ10     ゲダ   ざ ', '             ゴヂ   じ ',
            ' ·ぁぁぁぁぁぁぁぁぉ  ザヅ  がず ', '             ジデバ ぎぜ ', '            ガズドビ ぐぞ ',
            '  ぢ べポ      ギゼ ブ げだ ', f'  づ ぼぱ @  {nick}', '  で  ぴ        100♂  ',
            '  どばパぷ              ', '   びピぺ     349/351” ', '   ぶプぽ # ぅ        ぇ ',
            '┌───────┌──────────┐', '│       │          │', '│       │▶FIGHT    │', '│       │          │',
            '│       │ PACK  RUN│', '└───────└──────────┘']


def move_menu(nick):
    rows = fight_menu(nick)
    rows[12:] = ['┌──────────────────┐', '│▶TACKLE   │TYPE/  │', '│ GROWL    │NORMAL │', '│ -        │ 30/ 30│',
                 '│ -        │       │', '└──────────────────┘']
    return rows


def no_pp_prompt(nick):
    """The game's refusal of a move with no PP, as a Gold run's screen held it: the text box covers the move
    list and the refused move's info box stays drawn above it."""
    rows = fight_menu(nick)
    rows[8:] = ['┌─────────┐   100♂  ', '│TYPE/    │         ', '│ FIGHTING│244/277” ', '│     0/20│       ぇ ',
                '┌──────────────────┐', '│                  │', "│There's no PP left │", '│                  │',
                '│for this move!    │', '└─────────────────▼┘']
    return rows


def disabled_prompt(nick):
    """The game's refusal of the disabled move. Its info box says "Disabled!" in place of the type (MoveInfoBox)."""
    rows = no_pp_prompt(nick)
    rows[9:12] = ['│         │         ', '│Disabled!│244/277” ', '│         │       ぇ ']
    rows[14:17] = ['│The move is       │', '│                  │', '│DISABLED!         │']
    return rows


def disabled_list(nick):
    """The move list itself, its cursor on the disabled move, before any refusal."""
    rows = disabled_prompt(nick)
    rows[12:] = ['    ┌───────────────┐', '    │ COMET PUNCH   │', '    │ COUNTER       │', '    │▶STRENGTH      │',
                 '    │ MEGA PUNCH    │', '    └───────────────┘']
    return rows


def counter_list(nick):
    """The battle's own move list, its cursor on Counter (no PP left), with Counter's info box above it."""
    rows = no_pp_prompt(nick)
    rows[12:] = ['    ┌───────────────┐', '    │ COMET PUNCH   │', '    │▶COUNTER       │', '    │ STRENGTH      │',
                 '    │ MEGA PUNCH    │', '    └───────────────┘']
    return rows


def party_menu(nick):
    rows = [''] * 18
    rows[1:12:2] = [f'▶  {nick:<10}349/351', '   MOPCHIEF  112/112', '   MOPTHIEF  110/110',
                    '   BROOMCEO   39/ 39', '   BROOMWITCH 96/ 96', '   MILKJURY   49/ 49']
    rows[2:12:2] = ['        100', '        ぃ41', '        ぃ37', '        ぃ18', '        ぃ28']
    rows[13] = ' CANCEL'
    rows[14:] = ['┌──────────────────┐', '│Choose a POKéMON. │', '│                  │', '└──────────────────┘']
    return rows


def which_screen(nick):
    rows = party_menu(nick)
    rows[14:] = ['┌──────────────────┐', '│Which   ?         │', '└──────────────────┘', '']
    return rows


def pack_quit(nick):
    return fight_menu(nick)[:12] + ['┌────────┬─────────┐', '│▶USE    │         │', '│ QUIT   │         │',
                                   '│        │         │', '│        │         │', '└────────┴─────────┘']


def dialogue(nick):
    rows = fight_menu(nick)
    rows[12:] = ['┌──────────────────┐', '│Shoot! It was so  │', '│                  │',
                 '│close too!        │', '└─────────────────▼┘', '']
    return rows


LAYOUTS = (fight_menu, move_menu, party_menu, which_screen, pack_quit, dialogue, no_pp_prompt, disabled_prompt)


def decision(policy, layout, nick, **values):
    return action_of(policy, screen(layout(nick)), **values)


@pytest.fixture(scope='module')
def new_policy(real_data):
    """Policies for one game, each in the state a new one starts in. Building one reads every map,
    which took most of the nickname sweep, so one is built per game and each call copies it."""
    from pokesim.gen2.policy import Policy
    template = Policy(real_data, seed=1, starter='cyndaquil')
    # Each copy shares the game data, as every policy built from it does.
    return lambda: copy.deepcopy(template, {id(real_data): real_data})


@pytest.mark.parametrize('layout', LAYOUTS)
def test_menu_words_as_nicknames_never_change_the_battle_decision(new_policy, layout):
    from pokesim.nicknames import POKEMON_NAMES
    names = sorted({*KEYWORDS, *POKEMON_NAMES, *name_pool()[:200]})
    neutral = decision(new_policy(), layout, 'ZZZZ')
    wrong = {}
    for nick in names:
        got = decision(new_policy(), layout, nick[:10])
        if got != neutral:
            wrong[nick] = got
    assert not wrong, f'{layout.__name__} expected {neutral}, differing nicknames {wrong}'


def test_cancel_nickname_on_the_fight_menu_is_not_the_party_menu(real_data):
    from pokesim.gen2.policy import Policy
    button, *_ = decision(Policy(real_data, seed=1, starter='cyndaquil'), fight_menu, 'CANCEL')
    assert button != 'b'


def test_prototype_nickname_does_not_skip_the_fight_menu(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    assert decision(policy, fight_menu, 'PROTOTYPE') == decision(policy, fight_menu, 'ZZZZ')


def test_mosquito_nickname_is_not_the_quit_item_menu(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    assert decision(policy, which_screen, 'MOSQUITO') == decision(policy, which_screen, 'ZZZZ')


def refused_move(real_data, layout, policy=None, **values):
    """The battle button for ``layout`` with a level 100 Hitmonchan out against a wild level 12 Nidoran♂, as
    in the Gold run the no-PP refusal held for 39 hours. Counter (slot 2) has no PP left."""
    from pokesim.gen2.policy import Policy
    lead = mon(species=107, level=100, moves=(4, 68, 70, 5), pp=(15, 0, 2, 20), hp=244, max_hp=277,
               stats=(277, 245, 199, 186, 109, 251))
    snapshot = screen(layout('ZZZZ'), party=[lead], in_battle=1, enemy_species=32, enemy_level=12)
    button, *_ = action_of(policy or Policy(real_data, seed=1, starter='cyndaquil'), snapshot, **values)
    return button


def test_a_learn_flag_left_from_an_earlier_battle_does_not_answer_the_battle_move_list(real_data):
    """The Gold run's saved policy still held the flag of a level-up learn from long before, since only the
    FIGHT menu's answer cleared it and every battle since was fled. The battle's own move list was then
    answered as the forget list: its target was Counter, the move a learn would replace, and A was pressed
    on it with no PP left. The forget list says "Which move should be forgotten?" and has no info box."""
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    policy.learning = True
    assert refused_move(real_data, counter_list, policy, wMenuCursorY=2) in ('up', 'down')
    assert not policy.learning


def test_the_no_pp_refusal_is_closed_with_b(real_data):
    """The refusal waits for A or B. The game counts the move list's cursor from 0 once A picked a move, so the
    move list's answer read Counter's slot as one above the target and pressed Down at the refusal for good."""
    assert refused_move(real_data, no_pp_prompt, wMenuCursorY=1) == 'b'


def test_the_disabled_refusal_is_closed_with_b(real_data):
    """Strength (slot 3) is disabled. The refusal is a text box too, over an info box that says "Disabled!"."""
    assert refused_move(real_data, disabled_prompt, wMenuCursorY=2, wPlayerDisableCount=0x35,
                        wDisabledMove=70) == 'b'


def test_the_disabled_info_box_alone_is_still_the_move_list(real_data):
    """With no refusal drawn, "Disabled!" is only the info box of the move under the cursor, and the move list
    is answered by moving to the move the battle picks."""
    assert refused_move(real_data, disabled_list, wMenuCursorY=3, wPlayerDisableCount=0x35,
                        wDisabledMove=70) in ('up', 'down')


def test_a_refused_remedy_is_not_rebuilt_every_battle_decision(real_data):
    from pokesim.gen2.menus import Remedy
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    potion, super_potion = real_data.items['POTION'], real_data.items['SUPER_POTION']
    hurt = screen(fight_menu('ZZZZ'), party=[mon(hp=10)], items=((potion, 3), (super_potion, 1)), frame=100)
    policy.blocked[Remedy(super_potion, 0, 1).key()] = 10**9
    assert action_of(policy, hurt) == (None, 0, 24)
    assert (policy.menu.item, policy.menu.slot) == (potion, 0)
    policy.menu = None
    policy.blocked[Remedy(potion, 0, 3).key()] = 10**9
    assert action_of(policy, hurt) != (None, 0, 24)
    assert policy.menu is None

def test_real_crystal_hang_screens_are_read_correctly(real_data):
    """The captured hang frames from the Crystal ROM now classify as the plain menus they are."""
    rows = fight_menu('CANCEL')
    masked = mask_hud(tuple(rows))
    assert 'CANCEL' not in '\n'.join(masked)
    assert '349/351' in '\n'.join(masked)
    roster = mask_roster(tuple(which_screen('MOSQUITO')))
    assert 'MOSQUITO' not in '\n'.join(roster)
    assert 'CANCEL' in '\n'.join(roster)


def test_hud_masking_keeps_hp_and_menu_frames():
    rows = fight_menu('CANCEL')
    masked = mask_hud(tuple(rows))
    assert masked[10] == rows[10] and masked[12:] == tuple(rows[12:])
    assert 'DITTO' not in masked[0] and 'CANCEL' not in masked[7]


def test_party_roster_is_not_mistaken_for_the_hud():
    rows = tuple(row.ljust(20) for row in party_menu('KEEPER'))
    assert mask_hud(rows) == rows
    assert 'KEEPER' not in '\n'.join(mask_roster(rows))


@pytest.mark.parametrize('word', sorted(MENU_WORDS))
def test_generated_names_never_equal_a_menu_word(word):
    assert word not in name_pool()
    assert word not in name_pool(('A',), ('B',))
    assert word not in name_pool(full_names=(word,))
    if len(word) <= 10:
        with pytest.raises(ValueError, match='menu word'):
            validate_parts({'nickname_prefixes': [], 'nickname_suffixes': [], 'nickname_names': [word]})


def test_default_pool_names_are_whole_word_safe_for_every_keyword():
    for name in name_pool():
        assert name not in MENU_WORDS
        text = ScreenText(name)
        for keyword in ('CANCEL', 'QUIT', 'FIGHT', 'PACK', 'SAVE', 'USE', 'YES'):
            assert keyword not in text, (name, keyword)


# Gen 1 classifiers

def test_gen1_vending_machine_needs_the_real_drink_labels():
    from pokesim.screen import Screen
    from test_events import snap
    from test_strategy import menu
    shown = Screen(menu({4: ' FRESH WATER  200', 6: ' SODA POP  300', 8: ' LEMONADE  350'}, (1, 5), top=(1, 4)))
    assert shown.kind(snap()) == 'vending'
    lookalike = Screen(menu({1: 'FRESH', 3: 'SODA', 5: 'LEMONADE', 8: 'RED', 9: '20/ 20'}, (1, 5), top=(1, 4)))
    assert lookalike.kind(snap()) != 'vending'


def test_gen1_released_nickname_does_not_abort_trade_preparation():
    from pokesim.screen import Screen
    from test_screen import fake_mem
    assert 'RELEASED' not in Screen(fake_mem({4: 'PRERELEASED', 6: 'RELEASEDX'})).text
    assert 'RELEASED' in Screen(fake_mem({4: 'RELEASED!'})).text


def test_gen1_pp_prompt_and_forget_prompt_remain_distinct():
    from pokesim.screen import Screen
    from test_champion_shop import shopper
    from test_strategy import menu
    s = shopper(textbox=True)
    pp = menu({8: '      SURF', 14: ' Raise PP of which', 16: ' technique'}, (5, 8), top=(5, 7))
    forget = menu({8: '      SURF', 14: ' Which move should', 16: ' be forgotten'}, (5, 8), top=(5, 7))
    assert Screen(pp).kind(s) == 'item_moves'
    assert Screen(forget).kind(s) == 'learn_move'
    nickname = menu({8: '      SURF', 14: ' PPUPPER of which', 16: ' PPUP'}, (5, 8), top=(5, 7))
    assert Screen(nickname).kind(s) != 'item_moves'


# Recovery

def test_policy_recovery_drops_plans_and_presses_back_out_buttons(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    policy.menu = object()
    policy.recover(1)
    assert policy.menu is None
    assert list(policy.rescue) == ['b', 'b', 'b']
    policy.recover(2)
    assert len(policy.rescue) == 24 and set(policy.rescue) <= {'up', 'down', 'left', 'right', 'a', 'b'}
    again = Policy(real_data, seed=1, starter='cyndaquil')
    again.recoveries = 1
    again.recover(2)
    assert again.rescue == policy.rescue


def test_rescue_buttons_are_played_before_the_normal_plan(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    policy.recover(1)
    snapshot = screen(['Huh?'] * 18, started=True, valid=True, in_battle=0)
    pressed = []
    for _ in range(3):
        pressed.append(policy.step(PolicyContext(snapshot, policy.clock, memory()))[0].button)
    assert pressed == ['b', 'b', 'b']
    assert policy.recoveries == 1


@pytest.mark.parametrize('name,limit', [('Teach', 'MENU_STEP_LIMIT'), ('Radio', 'MENU_STEP_LIMITS')])
def test_menu_tasks_give_up_after_their_step_limit(real_data, name, limit):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    ran = []
    menu = type(name, (), {'step': lambda self, snapshot, mem: ran.append(1) or 'press'})()
    policy.menu = menu
    cap = policy.MENU_STEP_LIMITS.get(name, policy.MENU_STEP_LIMIT)
    for _ in range(cap):
        assert policy.menu_step(None, None) == 'press'
    assert policy.menu_step(None, None) is None
    assert policy.menu is None
    assert 'made no progress' in policy.take_failure()
    assert policy.take_failure() is None
    assert len(ran) == cap


def test_a_release_the_pc_values_keep_is_refused_before_its_first_press(real_data, monkeypatch):
    # Crystal released five spares the visit had seen in its party, so every Release asks the release rule first.
    from pokesim.gen2 import release
    from pokesim.gen2.menus import Release
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    asked = []
    monkeypatch.setattr(release, 'may_release', lambda policy, snapshot, box, position: asked.append((box, position)))
    policy.menu, policy.clock = Release(2, 7, [141, 4321, [3, 4, 5, 6, 7]]), 100
    policy.menu_step(SimpleNamespace(frame=100), None)
    assert asked == [(2, 7)] and policy.menu is None
    assert policy.blocked[policy.task_key(Release(2, 7))] == REFUSED_SHORTCUT.until(100)


def test_a_refused_shortcut_waits_one_game_minute_across_a_reload(real_data, monkeypatch):
    # The wait used to count the emulator frame, which a reload sets back, so it lasted a minute
    # plus however far the reload went back.
    from pokesim.gen2 import release
    from pokesim.gen2.menus import Release
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    monkeypatch.setattr(release, 'may_release', lambda *args: False)
    policy.sp, policy.clock = 0xDFF0, 90000
    policy.menu = Release(2, 7, [141, 4321, [3, 4, 5, 6, 7]])
    policy.menu_step(SimpleNamespace(frame=90000), None)
    reloaded = SimpleNamespace(frame=1000)
    policy.clock += REFUSED_SHORTCUT.frames - 1
    assert not policy.allowed(Release(2, 7), reloaded)
    policy.clock += 1
    assert policy.allowed(Release(2, 7), reloaded)


def test_every_menu_task_has_a_step_limit():
    import inspect
    from pokesim.gen2 import menus
    assert 'MAX_STEPS' in inspect.getsource(menus.CoreTask.step)
    for name in ('Teach', 'Use', 'Storage', 'Forget', 'Remedy', 'ChangeBox', 'Learn'):
        assert issubclass(getattr(menus, name), menus.CoreTask), name
    assert 'RADIO_MAX_STEPS' in inspect.getsource(menus.Radio.step)
    assert menus.RADIO_MAX_STEPS < menus.MAX_STEPS


def make_emulator(**extra):
    from pokesim.gen2.emulator import Emulator
    events = []
    recoveries = []
    reloads = []
    policy = SimpleNamespace(recoveries=0, backouts=0, failure=None, details=lambda: {},
                             take_failure=lambda: None, idle=lambda snapshot: False,
                             waiting=lambda snapshot: False, recover=lambda level: recoveries.append(level),
                             hopeless_battle=lambda snapshot: False, goal=None, screen=lambda: None)
    values = dict(paused=False, manual_mode=False, preparation=None, store=SimpleNamespace(get=lambda key: None),
                  snapshot=SimpleNamespace(valid=True, started=True, map_name='Route 29'), frame=100000,
                  last_reload_frame=0, policy=policy, failure_streak=0, invalid_frame=None, battle_frame=None,
                  stuck_frame=100000, screen_frame=100000, progress_frame=100000,
                  play_clock=PlayClock(), progress_exempt=0, stall=SimpleNamespace(check=lambda frame, now: None))
    values.update(extra)
    emu = SimpleNamespace(**values)
    emu._unstick = lambda since, why: reloads.append(why)
    emu._check_stall = lambda: None
    emu._event = lambda event, snapshot: events.append(event)
    guard = lambda: Emulator._check_guards(emu)
    return emu, guard, recoveries, reloads, events


def test_unchanged_screen_escalates_policy_recovery_before_any_reload():
    from pokesim.gen2.emulator import SCREEN_FRAMES
    emu, guard, recoveries, reloads, _ = make_emulator(screen_frame=100000 - SCREEN_FRAMES)
    guard()
    assert recoveries == [1] and not reloads
    assert emu.screen_frame == emu.frame
    guard()
    assert recoveries == [1]


def test_recovery_level_rises_when_gentle_recovery_did_not_help():
    from pokesim.gen2.emulator import SCREEN_FRAMES
    emu, guard, recoveries, _, _ = make_emulator(screen_frame=100000 - SCREEN_FRAMES)
    emu.policy.recoveries = 1
    guard()
    assert recoveries == [2]


def test_glitched_state_and_repeated_menu_failures_reload_an_older_save():
    emu, guard, _, reloads, _ = make_emulator(invalid_frame=100000 - 601)
    guard()
    assert reloads == ['game state glitched']
    emu, guard, _, reloads, _ = make_emulator(failure_streak=3)
    guard()
    assert reloads == ['a menu task kept failing']


def test_hung_battle_and_no_position_change_reload():
    emu, guard, _, reloads, _ = make_emulator(battle_frame=100000 - config.BATTLE_TIMEOUT_SECONDS * 60 - 1)
    guard()
    assert reloads == ['battle never ended']
    emu, guard, _, reloads, _ = make_emulator(stuck_frame=100000 - config.STUCK_RELOAD_SECONDS * 60 - 1)
    guard()
    assert reloads == ['stuck']


def test_long_battle_that_keeps_bringing_out_new_opponents_is_not_hung():
    """Regression: a level 80 lead against Red's six Pokémon took about 50k frames, past the 54k
    battle timeout once healing was included, and the run reloaded a save from before Brock."""
    from pokesim.gen2.emulator import Emulator
    emu = SimpleNamespace(frame=0, battle_frame=None)
    seen = lambda species, level=80: SimpleNamespace(in_battle=2, enemy_species=species, enemy_level=level)
    Emulator._time_battle(emu, seen(25))
    assert emu.battle_frame == 0
    for frame, species in [(9000, 25), (18000, 196), (27000, 143), (36000, 25), (45000, 3), (54000, 6)]:
        emu.frame = frame
        Emulator._time_battle(emu, seen(species))
    assert emu.battle_frame == 54000
    emu.frame = 120000
    for species in (25, 196, 143):
        Emulator._time_battle(emu, seen(species))
    assert emu.battle_frame == 54000
    Emulator._time_battle(emu, SimpleNamespace(in_battle=0))
    assert emu.battle_frame is None and emu.battle_opponents == set()


def test_a_menu_failure_is_counted_once_per_failure():
    failures = deque(['The Teach menu task made no progress'])
    emu, guard, _, reloads, _ = make_emulator()
    emu.policy.take_failure = lambda: failures.popleft() if failures else None
    guard()
    assert emu.failure_streak == 1 and not reloads


def test_guards_stand_down_while_paused_or_in_manual_control():
    from pokesim.gen2.emulator import SCREEN_FRAMES
    for flag in ({'paused': True}, {'manual_mode': True}, {'preparation': {'phase': 'travelling'}}):
        emu, guard, recoveries, reloads, _ = make_emulator(screen_frame=100000 - SCREEN_FRAMES * 5,
                                                          stuck_frame=0, **flag)
        guard()
        assert not recoveries and not reloads
        assert emu.stuck_frame == emu.frame


def test_third_consecutive_unstick_raises_a_stuck_event():
    from pokesim.gen2.emulator import Emulator
    from test_supervision import ladder
    events = []
    saves = []
    emu = SimpleNamespace(supervisor=ladder(2), snapshot=SimpleNamespace(valid=True, started=True, map_name='Route 29'),
                          store=SimpleNamespace(autosaves=lambda: saves), play_clock=PlayClock(), adventure_seed=7,
                          policy=SimpleNamespace(recoveries=4, menu=None, on_restore=lambda: None,
                                                 collection={}, goal=None, decisions=0, in_league=lambda snapshot: False),
                          reloads=0, last_reload=0, audio=SimpleNamespace(clear=lambda: None),
                          statistics=SimpleNamespace(previous=None), options_written=(True, True), _tick=lambda n: None,
                          _reset_watch=lambda: None, _boot=lambda **_: SimpleNamespace(), _sync_clock=lambda: None,
                          pb=SimpleNamespace(stop=lambda save: None),
                          _event=lambda event, snapshot: events.append(event))
    Emulator._unstick(emu, 0.0, 'stuck')
    # With no save to go back to, a game past its intro plays on, so nothing is reloaded.
    assert emu.reloads == 0 and emu.supervisor.reloads == 3
    assert [event.type for event in events] == ['stall']
    assert events[0].title.startswith('Stuck?')


# Smaller fixes

def test_trade_inventory_before_the_game_starts_does_not_raise(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    assert policy.constant(SimpleNamespace(map=0)) == ''
    assert policy.constant(SimpleNamespace(map=987654)) == ''


def yes_no_snapshot(question):
    rows = [''] * 18
    rows[8] = '       ▶YES'
    rows[9] = '        NO'
    rows[13] = question
    return screen(rows, in_battle=0)


def test_unknown_yes_no_prompts_default_to_no(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    assert policy.unknown_yes_no(yes_no_snapshot('Save the game?')) == 'b'
    assert policy.unknown_yes_no(yes_no_snapshot('Put your money in the bank?')) == 'b'
    assert policy.unknown_yes_no(yes_no_snapshot('Heal your POKéMON?')) is None


def test_unknown_yes_no_refuses_three_times_then_lets_the_story_continue(real_data):
    from pokesim.gen2.policy import Policy
    policy = Policy(real_data, seed=1, starter='cyndaquil')
    question = yes_no_snapshot('Would you like a free lecture?')
    assert [policy.unknown_yes_no(question) for _ in range(5)] == ['b', 'b', 'b', None, 'b']


def test_full_pc_aborts_gen2_preparation_with_a_clear_error():
    from pokesim.gen2.menus import ChangeBox
    from pokesim.gen2.preparation import Preparation
    emu = SimpleNamespace(policy=SimpleNamespace(trade_spare=lambda snapshot, protect, wished: None))
    prep = Preparation(emu, {'protect': [], 'wished': []})
    with pytest.raises(ValueError, match='Every PC box is full'):
        prep.make_room(SimpleNamespace(box_counts=(20,) * 14, active_box=0))
    assert prep.make_room(SimpleNamespace(box_counts=(20, 20, 7, 20), active_box=0)) == ChangeBox(2)


def test_stale_trade_hold_is_cleared_when_the_exchange_is_gone(monkeypatch):
    from pokesim.gen2.emulator import Emulator
    monkeypatch.setattr('pokesim.runtime.participant._records', lambda store: [{'id': 'other', 'phase': 'staged'}])
    data = {'trade_hold': {'id': 'gone'}}
    store = SimpleNamespace(get=data.get, set=data.__setitem__)
    Emulator._clear_stale_hold(SimpleNamespace(store=store))
    assert data['trade_hold'] is None


def test_walking_an_egg_toward_hatching_is_progress():
    """A Day Care walk outlasts the no-progress limit, so each egg cycle and each hatch must count.

    A hatched egg keeps its species, level and experience, so a run breeding a species it already
    owns once looked idle for its whole walk and was reloaded, losing the eggs it had hatched.
    """
    from pokesim.gen2.emulator import progress_key

    def key(*party, steps=0, compatible=False):
        snapshot = SimpleNamespace(event_flags=bytes(64), badges=0, owned=frozenset({7}), items=(), party=party,
                                   step_count=steps, breeding_compatible=compatible)
        return progress_key(10, 3, snapshot)

    lead = mon(species=7, level=40, experience=60000, friendship=70)
    egg = lambda cycles: mon(species=7, level=5, experience=135, egg=True, friendship=cycles)
    assert key(lead, egg(20)) == key(lead, egg(20))
    assert key(lead, egg(19)) != key(lead, egg(20))
    hatched = mon(species=7, level=5, experience=135, friendship=120)
    assert key(lead, hatched) != key(lead, egg(0))
    # Friendship of a hatched Pokémon rises while walking without ever ending, so it is not progress.
    assert key(mon(species=7, level=40, experience=60000, friendship=71), hatched) == key(lead, hatched)
    assert key(lead, mon(species=7, level=5, experience=135, friendship=121)) == key(lead, hatched)
    # Each step while a compatible pair waits is another draw at an egg; once it is made, steps are just walking.
    assert key(lead, steps=41, compatible=True) != key(lead, steps=40, compatible=True)
    assert key(lead, steps=41) == key(lead, steps=40)


def test_reordering_the_party_is_not_progress():
    """A swap moves no member, level or experience, so it must not reset the no-progress clock.

    Two setup steps that undid each other swapped a Silver party's lead back and forth with no trip started,
    and each swap read as progress, so neither the stuck nor the no-progress guard ever saw the loop.
    """
    from pokesim.gen2.emulator import progress_key

    def key(*party):
        snapshot = SimpleNamespace(event_flags=bytes(64), badges=0, owned=frozenset({7, 9}), items=(), party=party,
                                   step_count=0, breeding_compatible=False)
        return progress_key(10, 3, snapshot)

    first = mon(species=7, level=40, experience=60000, friendship=70)
    second = mon(species=9, level=36, experience=45000, friendship=70)
    third = mon(species=7, level=40, experience=60000, friendship=70)
    assert key(first, second) == key(second, first)
    assert key(first, second, third) == key(third, first, second)
    # A member that leaves, joins or gains experience is still progress.
    assert key(first, second) != key(first)
    assert key(first, second) != key(first, second, third)
    assert key(first, second) != key(second, mon(species=7, level=40, experience=60100, friendship=70))


def test_gen2_preparation_hands_an_unloaded_map_to_the_policy(monkeypatch):
    """A reset during a Cable Club walk reads map 0, which has no layout to look up.

    Preparation asked the navigator for that map's collision, and the KeyError ended a live Crystal run.
    """
    import time
    from pokesim.gen2 import preparation
    from pokesim.runtime.policy import Action
    monkeypatch.setattr(preparation, 'Memory', lambda memory, data: SimpleNamespace())
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    pressed = Action('a', 8, 52)
    regions = SimpleNamespace(observe=lambda mid, grid: None)
    nav = SimpleNamespace(regions=regions, collision=lambda snapshot, memory: pytest.fail('collision read for an unloaded map'))
    policy = SimpleNamespace(nav=nav, menu=None, in_league=lambda snapshot: False,
                             step=lambda ctx: [pressed])
    emu = SimpleNamespace(policy=policy, data=SimpleNamespace(maps={1: {}}), pb=SimpleNamespace(memory=None), frame=10,
                          play_clock=SimpleNamespace(frames=10))
    prep = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    snapshot = SimpleNamespace(map=0, started=True, in_battle=False)
    assert prep.advance(snapshot) is pressed


def screen_memory(rows, version):
    """A Gen II memory that shows ``rows``, so Core's own classifier names the screen."""
    from collections import defaultdict
    from pokecore.gen2.charmap import charmap
    from pokecore.shortcuts import gen2ui
    codes = {' ': 0x7F}
    for tile, value in sorted(charmap(version).items()):
        if len(value) == 1:
            codes.setdefault(value, tile)
    banks = defaultdict(lambda: bytearray(0x10000))
    banks[0][0xFF40] = 0x80
    symbols = gen2ui.tables(version).symbols
    bank, address = symbols['wTilemap']
    banks[bank][address:address + 360] = bytes(codes[char] for row in rows for char in row)
    # The game has started.
    bank, address = symbols['wGameTimerPaused']
    banks[bank][address] = 1

    class Memory:
        def __getitem__(self, key):
            bank, address = key if isinstance(key, tuple) else (0, key)
            return banks[bank][address]
    return Memory()


def prepare_on_screen(monkeypatch, rows, version, script):
    """Preparation's next press on a screen showing ``rows`` while ``script`` is in wScriptRunning."""
    from pokesim.gen2 import preparation
    monkeypatch.setattr(preparation, 'Memory', lambda memory, data: SimpleNamespace(byte=lambda name: script))
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    regions = SimpleNamespace(observe=lambda mid, grid: None)
    nav = SimpleNamespace(regions=regions, collision=lambda snapshot, memory: None, observe=lambda snapshot: None)
    policy = SimpleNamespace(nav=nav, menu=None, in_league=lambda snapshot: False,
                             step=lambda ctx: pytest.fail('the policy is not asked during preparation'))
    emu = SimpleNamespace(policy=policy, data=SimpleNamespace(maps={1: {}}, game=version),
                          pb=SimpleNamespace(memory=screen_memory(rows, version)), frame=10,
                          play_clock=SimpleNamespace(frames=10))
    prep = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    snapshot = SimpleNamespace(map=1, x=5, y=5, started=True, in_battle=False, tiles=rows, text='\n'.join(rows),
                               party=(), box_counts=(0,), active_box=0)
    return prep.advance(snapshot)


def test_gen2_preparation_closes_a_start_menu_the_policy_left_open(monkeypatch):
    """A live Silver trade began while the policy had the start menu open to Fly.

    The menu runs as a script, so preparation pressed A and opened the party screen, then B closed it
    back to the start menu. The two repeated until the preparation deadline ran out.
    """
    rows = ['          ┌────────┐', '          │        │', '          │ POKéDEX│', '          │        │',
            '          │▶POKéMON│', '          │        │', '          │ PACK   │', '          │        │',
            '          │ SILVER │', '          │        │', '          │ SAVE   │', '          │        │',
            '          │ OPTION │', '          │        │', '          │ EXIT   │', '          │        │',
            '          └────────┘', ' ' * 20]
    assert prepare_on_screen(monkeypatch, rows, 'silver', 1).button == 'b'


def test_gen2_preparation_closes_the_pack_the_policy_left_open(monkeypatch):
    """A live Crystal trade began with the Pack open on a key item, in Goldenrod City.

    The item's description box and the running script both read as text to press A through, so
    preparation opened the item menu, used or quit it, and came back to the Pack for 15 minutes,
    until the Cable Club timeout. These are that screen's rows.
    """
    blank = ' ' * 20
    rows = [blank, blank, '        SQUIRTBOTTLE', blank, '       ▶BASEMENT KEY', blank, '        CARD KEY    ', blank,
            '        CLEAR BELL  ', blank, '        GOOD ROD    ', blank, '┌──────────────────┐',
            '│                  │', '│Opens doors.      │', '│                  │', '│                  │',
            '└──────────────────┘']
    assert prepare_on_screen(monkeypatch, rows, 'crystal', 255).button == 'b'


def test_gen2_preparation_runs_the_bicycle_registration_its_walk_starts(monkeypatch):
    """A Silver trade owned the Bicycle with nothing registered to SELECT, in the Goldenrod Bike Shop.

    The walk to the Pokémon Center gave the policy a task that registers it and waited a step. Preparation
    clears the policy's menu on every step, so the task never ran and the trainer stood still until the
    preparation deadline.
    """
    from pokesim.gen2 import preparation
    from pokesim.runtime.policy import Action
    monkeypatch.setattr(preparation, 'Memory', lambda memory, data: SimpleNamespace(byte=lambda name: 0))
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    register = SimpleNamespace(step=lambda snapshot, mem: 'start')

    def walk(snapshot, memory, path):
        policy.menu = register
        return Action(None, 0, 24)

    regions = SimpleNamespace(observe=lambda mid, grid: None)
    nav = SimpleNamespace(regions=regions, collision=lambda snapshot, memory: None, observe=lambda snapshot: None,
                          toward=lambda snapshot, mid, goals, memory, surf=False: ['right'] * 24)
    center = SimpleNamespace(map_name='GOLDENROD_POKECENTER_1F', x=9, y=2)
    policy = SimpleNamespace(nav=nav, menu=None, in_league=lambda snapshot: False, walk=walk,
                             heal=SimpleNamespace(offer=lambda policy, snapshot: (center, None)),
                             step=lambda ctx: pytest.fail('the policy is not asked during preparation'))
    rows = [' ' * 20] * 18
    emu = SimpleNamespace(policy=policy, data=SimpleNamespace(maps={1: {}}, game='crystal',
                                                              map_ids={'GOLDENROD_POKECENTER_1F': 2836}),
                          pb=SimpleNamespace(memory=screen_memory(rows, 'crystal')), frame=10,
                          play_clock=SimpleNamespace(frames=10))
    prep = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    poisoned = SimpleNamespace(species=152, egg=False, status=8, hp=20, moves=(33,))
    snapshot = SimpleNamespace(map=1, x=29, y=30, badges=0, started=True, in_battle=False, tiles=rows, text='',
                               party=(poisoned,), box_counts=(0,), active_box=0)
    assert prep.advance(snapshot).button is None
    assert prep.advance(snapshot).button == 'start'


def pressing_through(monkeypatch, frame=0):
    """A preparation that presses A through a running script on one spot, as the live Pack stall did."""
    from pokesim.gen2 import preparation
    from pokesim.runtime.policy import Action
    monkeypatch.setattr(preparation, 'Memory', lambda memory, data: SimpleNamespace(byte=lambda name: 1))
    monkeypatch.setattr(preparation, 'update_world', lambda regions, snapshot: None)
    monkeypatch.setattr(preparation, 'current_screen', lambda memory, game: 'overworld')
    saved = {}
    regions = SimpleNamespace(observe=lambda mid, grid: None)
    nav = SimpleNamespace(regions=regions, collision=lambda snapshot, memory: None, observe=lambda snapshot: None)
    policy = SimpleNamespace(nav=nav, menu=None, in_league=lambda snapshot: False, on_restore=lambda: None,
                             step=lambda ctx: [Action('a', 8, 32)])
    emu = SimpleNamespace(policy=policy, data=SimpleNamespace(maps={1: {}}, game='crystal'),
                          pb=SimpleNamespace(memory=None), frame=frame, play_clock=SimpleNamespace(frames=frame),
                          store=SimpleNamespace(set=saved.__setitem__))
    emu.preparation = preparation.Preparation(emu, {'started_frame': 0, 'protect': [], 'wished': []})
    rows = [' ' * 20] * 18
    return emu, SimpleNamespace(map=1, x=5, y=5, started=True, in_battle=False, tiles=rows, text='', party=(),
                                box_counts=(3,), active_box=0)


def test_gen2_preparation_gives_up_once_it_stops_making_progress(monkeypatch):
    """The live Crystal trade in the Pack pressed A on one spot for 15 minutes, until the coordinator gave up.

    Nothing but the deadline ended a preparation that stood still. The longest pause in 120 traced Gen II
    preparations that reached the Cable Club was 2,056 frames, at a PC, so a minute of game time on one
    spot with the same party and boxes now ends it by name. A battle is the policy's, so it starts the
    minute again.
    """
    emu, snapshot = pressing_through(monkeypatch)
    prep = emu.preparation
    for frame in range(0, 3000, 40):
        emu.frame = frame
        assert prep.step(snapshot).button == 'a'
    emu.frame = 3000
    prep.step(SimpleNamespace(**{**vars(snapshot), 'in_battle': True}))
    for frame in range(3040, 6600, 40):
        emu.frame = frame
        assert prep.step(snapshot).button == 'a'
    assert emu.preparation is prep
    emu.frame = 6680
    prep.step(snapshot)
    assert emu.preparation is None
    assert prep.state['phase'] == 'failed'
    assert prep.state['error'] == 'Cable Club preparation stopped making progress'


def test_preparations_give_up_inside_the_coordinators_wait(monkeypatch):
    """The coordinator waits 900 real seconds for a preparation, and Gen I and Gen II gave themselves 108,000
    frames, 1,800 seconds at normal speed. A slow walk ran out the coordinator's wait first, and it failed
    without the preparation's own reason."""
    import inspect
    from pokesim.app.coordinator import Coordinator
    from pokesim.runtime import preparation as gen1
    waited = Coordinator(SimpleNamespace(registry=None)).prepare_timeout * 60
    assert inspect.signature(gen1.begin).parameters['max_frames'].default < waited
    emu, snapshot = pressing_through(monkeypatch, frame=waited)
    with pytest.raises(ValueError, match='before the preparation deadline'):
        emu.preparation.advance(snapshot)
