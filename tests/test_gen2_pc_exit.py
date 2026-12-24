"""A Pokémon Center PC left open with no menu task must be closed, and must never become the reload point."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from pokesim.runtime.policy import PolicyContext
from pokecore.textmatch import ScreenText

PC_LIST = [
    '┌──────────────┐べべべべ',
    '│              │べべべべ',
    '│{0}BILL  PC     │べべべべ',
    '│              │べべべべ',
    '│ CASEY  PC    │べべべべ',
    '│              │べべべべ',
    '│ PROF.OAK  PC │べべべべ',
    '│              │べべべべ',
    '│ HALL OF FAME │べべべべ',
    '│              │べべべべ',
    '│{1}TURN OFF     │べべべべ',
    '└──────────────┘べべべべ',
    '┌──────────────────┐',
    '│                  │',
]


def pc_screen(first, second, *, cursor='bill'):
    """The PC list from a live Crystal stall, with the two message lines under it."""
    marks = ('▶', ' ') if cursor == 'bill' else (' ', '▶')
    rows = [row.format(*marks) if '{' in row else row for row in PC_LIST]
    rows += [f'│{first:<18}│', '│                  │', f'│{second:<18}│', '└─────────────────▼┘']
    return SimpleNamespace(tiles=tuple(rows), text=ScreenText('\n'.join(rows)))


@pytest.mark.parametrize('first,second', [('BILL  PC', 'accessed.'), ('POKéMON Storage', 'System opened.'),
                                          ('CASEY turned on', 'the PC.')])
def test_a_message_over_the_pc_list_is_dismissed_not_navigated(first, second):
    from pokesim.gen2.menus import close_pc
    # The live run pressed down here for hours: the message holds the cursor on BILL's PC.
    assert close_pc(pc_screen(first, second)) == 'b'


def test_the_pc_list_itself_is_navigated_to_turn_off():
    from pokesim.gen2.menus import close_pc
    assert close_pc(pc_screen('Access whose PC?', '')) == 'down'
    assert close_pc(pc_screen('Access whose PC?', '', cursor='off')) == 'a'


def test_policy_backs_out_of_an_ownerless_pc_and_reports_it(data, monkeypatch):
    from pokesim.gen2 import policy as module
    from pokesim.gen2.policy import Policy
    monkeypatch.setattr(module, 'update_world', lambda *args: None)
    policy = Policy(data, seed=1, starter='cyndaquil')
    policy.naming.step = lambda snapshot, mem: None
    policy.unloaded = lambda snapshot: False
    screen = pc_screen('BILL  PC', 'accessed.')
    snapshot = SimpleNamespace(**vars(screen), started=True, valid=True, in_battle=0, hall_of_fame_count=0,
                               map=data.map_ids['OLIVINE_POKECENTER_1F'], party=(), event_flags=bytes(256))
    memory = SimpleNamespace(byte=lambda name: 0)
    from pokesim.gen2 import contest, ruins, tower
    monkeypatch.setattr(ruins, 'control', lambda *args: None)
    monkeypatch.setattr(contest, 'control', lambda *args: None)
    monkeypatch.setattr(tower, 'control', lambda *args: None)
    action, = policy.step(PolicyContext(snapshot, policy.clock, memory))
    assert action.button == 'b'
    assert policy.mode == 'Close the PC' and policy.backing_out


def test_reload_prefers_a_save_taken_outside_any_menu(tmp_path):
    from pokesim.gen2.emulator import SCREEN_FRAMES, reload_target
    saves = [tmp_path / f'auto-{index}.state' for index in range(4)]
    metadata = {saves[0]: {'frame': 1000, 'settled': True},
                saves[1]: {'frame': 2000, 'policy_state': {'menu': None}},
                saves[2]: {'frame': 3000, 'policy_state': {'menu': {'kind': 'Storage'}}},
                saves[3]: {'frame': 4000, 'settled': False}}
    since = 4000 + SCREEN_FRAMES + 1
    # Older saves without the flag count as settled when no menu task was saved.
    assert reload_target(list(metadata.items()), since) is saves[1]
    metadata[saves[1]] = {'frame': 2000, 'settled': False}
    assert reload_target(list(metadata.items()), since) is saves[0]
    metadata[saves[0]] = {'frame': 1000, 'settled': False}
    # With nothing settled, the newest old enough save is still better than none.
    assert reload_target(list(metadata.items()), since) is saves[3]


def autosaving(**fields):
    """An emulator stub at an autosave, and the list its saves land in."""
    writes = []
    store = SimpleNamespace(get=lambda key: None, set=lambda key, value: None, transaction=nullcontext)
    emu = SimpleNamespace(store=store, snapshot=None, frame=10, screen_frame=10, battle_frame=None,
                          play_clock=SimpleNamespace(state_dict=dict), steps=SimpleNamespace(flush=lambda force: None),
                          statistics=SimpleNamespace(flush=lambda snapshot: None),
                          _write_autosave=lambda: writes.append(1) or 'saved',
                          policy=SimpleNamespace(backing_out=False, menu=None, monitor_tables=SimpleNamespace(flush=dict)))
    vars(emu).update(fields)
    return emu, writes


def test_no_autosave_while_backing_out_of_an_ownerless_screen():
    from pokesim.gen2.emulator import Emulator
    emu, writes = autosaving()
    assert Emulator._autosave(emu) == 'saved'
    emu.policy.backing_out = True
    assert Emulator._autosave(emu) is None
    assert writes == [1]


def test_no_autosave_while_a_preparation_has_a_release_open():
    """The save keeps only the policy's menu, so a load would leave the preparation's release at its question
    with no task, and the talk's A could answer YES."""
    from pokesim.gen2.emulator import Emulator
    from pokesim.gen2.menus import ChangeBox, Release
    emu, writes = autosaving(preparation=SimpleNamespace(menu=Release(2, 7)))
    assert Emulator._autosave(emu) is None and writes == []
    emu.preparation.menu = ChangeBox(3)
    assert Emulator._autosave(emu) == 'saved'


def test_return_from_cable_steps_off_the_stairs_instead_of_pressing_a(data):
    # Live Crystal: a trade cancelled on the Pokémon Center 2F stairs left the player standing on
    # them, and "Return downstairs after the Cable Club" pressed A there until the watchdog fired.
    from pokesim.gen2.navigation import DIRS
    from pokesim.gen2.policy import Policy
    policy = Policy(data, seed=1, starter='cyndaquil')
    upstairs = data.map_ids['POKECENTER_2F']
    snapshot = SimpleNamespace(map=upstairs, x=0, y=7, frame=0, badges=0, party=(), items=(), objects=(),
                               event=lambda name: False)
    assert policy.nav.toward(snapshot, upstairs, [(0, 7)]) == []
    action = policy.step_off(snapshot, None, False)
    assert action.button in DIRS
    # One tile over, the way back onto the stairs is an ordinary step, which takes them.
    dx, dy = DIRS[action.button]
    beside = SimpleNamespace(**{**vars(snapshot), 'x': dx, 'y': 7 + dy})
    back = {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}[action.button]
    assert policy.nav.toward(beside, upstairs, [(0, 7)]) == [back]
