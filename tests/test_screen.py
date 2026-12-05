import pytest

from pokesim.ram import W_TILEMAP
from pokesim.screen import Screen


def encode(text: str) -> bytes:
    out = []
    for ch in text:
        if "A" <= ch <= "Z":
            out.append(0x80 + ord(ch) - ord("A"))
        elif "a" <= ch <= "z":
            out.append(0xA0 + ord(ch) - ord("a"))
        elif ch == " ":
            out.append(0x7F)
        elif ch == "/":
            out.append(0xF3)
        else:
            out.append(0x7F)
    return bytes(out)


def fake_mem(lines: dict[int, str]) -> bytearray:
    mem = bytearray(0x10000)
    for r in range(18):
        mem[W_TILEMAP + r * 20:W_TILEMAP + (r + 1) * 20] = bytes([0x7F]) * 20
    for r, text in lines.items():
        enc = encode(text.ljust(20)[:20])
        mem[W_TILEMAP + r * 20:W_TILEMAP + r * 20 + 20] = enc
    return mem


def test_battle_menu():
    scr = Screen(fake_mem({14: "         FIGHT PKMN ", 16: "         ITEM  RUN  "}))
    assert scr.battle_menu and not scr.list_menu and not scr.yes_no


def test_list_menu_and_yes_no():
    assert Screen(fake_mem({4: "     CANCEL         "})).list_menu
    scr = Screen(fake_mem({12: "  YES", 13: "  NO"}))
    assert scr.yes_no
    assert Screen(fake_mem({12: "  BUY", 13: "  SELL"})).shop
    assert Screen(fake_mem({12: "  WITHDRAW"})).pc
    assert Screen(fake_mem({5: "  A B C D E F G H I "})).naming
    assert not Screen(fake_mem({})).battle_menu


def test_yes_no_ignores_pokemon_names_behind_confirmation():
    from test_events import snap
    from test_strategy import menu

    for cursor_row in (8, 10):
        memory = menu({8: '     MR MIME    ?YES?',
                       10: '     HITMONLEE  ?NO ?'},
                      (15, cursor_row), top=(15, 8))
        screen = Screen(memory)
        assert screen.yes_no
        assert screen.kind(snap(textbox=True)) == 'yes_no'


def test_yes_no_requires_complete_labels_in_the_selected_column():
    from test_strategy import menu

    memory = menu({4: '     YESMAN', 6: '     NOBODY', 8: '     CANCEL'},
                  (4, 4), top=(4, 4))
    assert not Screen(memory).yes_no
    memory = menu({4: '     CANCEL', 8: '               YES', 10: '               NO'},
                  (4, 4), top=(4, 4))
    assert not Screen(memory).yes_no


@pytest.mark.parametrize('prize', ['SCYTHER', 'PINSIR'])
@pytest.mark.parametrize('index', [0, 1])
def test_prize_confirmation_uses_active_cursor_over_visible_prize_cursor(prize, index):
    from pokesim.policies.progression import Goal
    from pokesim.policies.strategic import StrategicPolicy
    from test_events import snap
    from test_strategy import menu

    memory = menu({4: f'  {prize}', 6: '  DRATINI',
                   8: '  PORYGON     ? YES?', 10: '  NO THANKS   ? NO ?',
                   14: ' So, you want', 16: ' PORYGON?'},
                  (15, 8 + 2 * index), index=index, top=(15, 8))
    memory[W_TILEMAP + 8 * 20 + 1] = 0xED
    screen = Screen(memory)
    snapshot = snap(textbox=True)
    assert screen.cursor == (15, 8 + 2 * index)
    assert screen.kind(snapshot) == 'yes_no'

    policy = StrategicPolicy(0)
    policy.goal = Goal('collect_prize', 'Collect Porygon', 'Exchange saved coins')
    action = policy._dispatch(snapshot, screen, screen.kind(snapshot), memory)[0]
    assert action.button == ('a' if index == 0 else 'up')


def test_cursor_fallback_preserves_menus_with_single_row_spacing():
    from test_strategy import menu

    memory = menu({13: '      TACKLE', 14: '      GROWL'},
                  (5, 14), index=1, top=(5, 13))
    assert Screen(memory).cursor == (5, 14)


def test_menu_coordinates_without_visible_cursor_do_not_create_one():
    from pokesim.screen import W_TOP_MENU_X, W_TOP_MENU_Y
    from test_events import snap

    memory = fake_mem({8: '                YES', 10: '                NO'})
    memory[W_TOP_MENU_X], memory[W_TOP_MENU_Y] = (15, 8)
    screen = Screen(memory)
    assert screen.cursor is None
    assert screen.kind(snap(textbox=True)) == 'dialogue'


# The Pokédex data page a Fuchsia pen sign opened in a traced run, as tile ids. Every letter and digit is blanked but
# the HT and WT labels, so it holds no name, number or entry. It has no text box and no cursor.
DEX_PAGE = bytes.fromhex(
    "6364646464646464646464646464646464646465662a231c150e07007f7f"
    "7f7f7f7f7f7f7f7f7f67662b241d160f08017f7f7f7f7f7f7f7f7f7f7f67"
    "662c251e171009027f7f7f7f7f7f7f7f7f7f7f67662d261f18110a037f7f"
    "7f7f7f7f7f7f7f7f7f67662e272019120b047f7f7f7f7f7f7f7f7f7f7f67"
    "662f28211a130c057f87937f7f7f607f7f617f67663029221b140d067f7f"
    "7f7f7f7f7f7f7f7f7f67667f74f27f7f7f7f7f96937f7f7f7f7f7f7f7f67"
    "68696b696b696b696b6b6b6b696b696b696b696a667f7f7f7f7f7f7f7f7f"
    "7f7f7f7f7f7f7f7f7f67667f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f67"
    "667f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f67667f7f7f7f7f7f7f7f7f"
    "7f7f7f7f7f7f7f7f7f67667f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f67"
    "667f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f67667f7f7f7f7f7f7f7f7f"
    "7f7f7f7f7f7f7f7f7f676c6f6f6f6f6f6f6f6f6f6f6f6f6f6f6f6f6f6f6e")


def test_a_pokedex_page_over_the_overworld_waits_for_a_button():
    # A sign or a prize ball opens it outside battle. Read as the overworld, the walk went on pressing A at the sign
    # that opened it, and opened it again.
    from test_events import snap

    memory = bytearray(0x10000)
    memory[W_TILEMAP:W_TILEMAP + 360] = DEX_PAGE
    assert Screen(memory).kind(snap()) == 'dialogue'
    assert Screen(fake_mem({})).kind(snap()) == 'overworld'


def test_the_diploma_waits_for_a_button():
    # The diploma fills the screen inside its own border, so the text box corner is not where a text box puts it.
    from test_events import snap

    memory = fake_mem({2: '      Diploma', 6: '  Congrats! This', 16: '         GAME FREAK'})
    assert Screen(memory).kind(snap()) == 'dialogue'


def test_rows_decodes_every_tile_value_the_old_way():
    """A screen covering all 256 tile ids decodes as the per-tile implementation did."""
    from pokesim.ram import decode_text
    from pokesim.screen import rows

    mem = bytearray(0x10000)
    for i in range(360):
        mem[W_TILEMAP + i] = i % 256
    expected = ["".join(decode_text(bytes([mem[W_TILEMAP + r * 20 + c]])) or " " for c in range(20))
                for r in range(18)]
    assert rows(mem) == expected
