"""Read menus from screen rows, and blank nicknames, such as CANCEL, that a text search would read as labels."""
import re

from ..textmatch import ScreenText as ScreenText, has_word as has_word

KEEP = set('│┌┐└┘─▶▷▼×')


def _blank(row, start, stop):
    chars = list(row)
    for col in range(start, min(stop, len(chars))):
        if chars[col] not in KEEP:
            chars[col] = ' '
    return ''.join(chars)


def is_roster(rows):
    """The party list shows nicknames on odd rows starting at column 3."""
    if len(rows) < 14 or rows[0].strip():
        return False
    named = [row for row in rows[1:12:2] if row[3:4].strip() and not row[1:3].strip(' ▶▷')]
    return bool(named) and all(not rows[index][:3].strip(' ▶▷') for index in range(1, 12, 2))


def mask_hud(rows):
    if is_roster(rows):
        return tuple(rows)
    out = list(rows)
    out[0] = _blank(out[0], 0, 13)
    out[7] = _blank(out[7], 9, 20)
    return tuple(out)


def mask_roster(rows):
    if not is_roster(rows):
        return tuple(rows)
    out = list(rows)
    for index in range(1, 12, 2):
        stop = 11 if '│' in out[index][11:14] else 13
        out[index] = _blank(out[index], 3, stop)
    return tuple(out)


def menu_label(row):
    """The label of one screen row, without frame, cursor, item number, a leading kana
    column or the pack image in columns 0 to 4 beside TM and HM rows."""
    if row.count('│') >= 2:
        row = row.rsplit('│', 2)[-2]
    if any('\u3040' <= char <= '\u30ff' for char in row[:5]):
        row = row[5:]
    if re.match(r'(?:H\d|\d{2})[\s▶▷]', row[5:]):
        row = row[5:]
    return re.sub(r'^[\s│▷▶]*(?:H?\d+[\s▷▶]*)?', '', row).strip(' │')


def choose(rows, label, *, exact=False):
    """One button toward ``label`` in a vertical menu: 'a' on it, 'down' or 'up' toward it.

    ``label`` matches a whole word, ignoring case, or the whole row label when ``exact``.
    None when the label or the ▶ cursor is not on screen.
    """
    wanted = label.casefold()
    target = next((i for i, row in enumerate(rows)
                   if (menu_label(row).casefold() == wanted if exact else has_word(row.casefold(), wanted))), None)
    cursor = next((i for i, row in enumerate(rows) if '▶' in row), None)
    if target is None or cursor is None:
        return None
    return 'a' if target == cursor else 'down' if target > cursor else 'up'


def close_pc(rows, text):
    """The button that leaves a Pokémon Center PC whose list (BILL's PC ... TURN OFF) is on screen.

    The list stays drawn under messages such as "BILL's PC accessed.", which hold the cursor
    until B dismisses them.
    """
    if 'whose PC' in text:
        return choose(rows, 'TURN OFF') or 'b'
    return 'b'
