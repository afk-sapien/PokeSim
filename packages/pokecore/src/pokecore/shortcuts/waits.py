"""Whether the game waits for a button, read from live stack words.

- Red, Blue and Yellow poll every menu in HandleMenuInput_, whose loop calls AnimatePartyMon,
  JoypadLowSensitivity and HandleDownArrowBlinkTiming.
- Gold, Silver and Crystal enter every menu through StaticMenuJoypad or ScrollingMenuJoypad, whose
  farcall of the menu loop returns to one address in the home bank.

The game counts a button as pressed only when its previous read saw it up, so the held byte that read
leaves must be zero. JoypadLowSensitivity (Gen 1) and JoyTextDelay (Gen 2) load that byte right after
the read, which gives its address."""
from __future__ import annotations

import re

from .gen2ui import cont_returns
from .screens import _wait_returns, stack_words

# HandleMenuInput_: ... / push hl / ld a, [wPartyMenuAnimMonEnabled] / and a / jr z / ... / call AnimatePartyMon
# by Bankswitch / pop hl / call JoypadLowSensitivity / ldh a, [hJoy5] / and a / jr nz / push hl / hlcoord / call
# HandleDownArrowBlinkTiming.
_GEN1_MENU = (rb'\xaf\xea..\xcd..\xcd..\xe5\xfa..\xa7\x28.\x06.\x21..\xcd..(?P<anim>)\xe1\xcd..(?P<joypad>)'
              rb'\xf0.\xa7\x20.\xe5\x21..\xcd..(?P<arrow>)')
# StaticMenuJoypad and ScrollingMenuJoypad: ld hl, loop / ld a, 9 / rst FarCall / call GetMenuJoypad / ret.
_GEN2_MENU = rb'\x21..\x3e\x09\xcf(?P<back>)\xcd..\xc9'
# JoypadLowSensitivity and JoyTextDelay: call the joypad read / ldh a, [flag] / and a / ldh a, [pressed] /
# jr z, +2 / ldh a, [held] / ldh [out], a. The held byte is hJoyHeld in Gen 1 and hJoyDown in Gen 2.
_HELD = rb'\xcd..\xf0.\xa7\xf0.\x28\x02\xf0(?P<held>.)\xe0'
_CACHE = {}


def _waits(memory):
    """(stack words that mean the game waits, address of the held byte its joypad read leaves)."""
    header = bytes(memory[0x134:0x150])
    if header not in _CACHE:
        home = bytes(memory[0:0x4000])
        text, pokedex = _wait_returns(memory)
        returns = set()
        if text:
            menus = list(re.finditer(_GEN1_MENU, home, re.DOTALL))
            returns = text | pokedex
            if len(menus) == 1:
                returns |= {menus[0].start(name) for name in ('anim', 'joypad', 'arrow')}
        elif prompts := cont_returns(memory):
            menus = list(re.finditer(_GEN2_MENU, home, re.DOTALL))
            returns = set(prompts)
            if len(menus) == 2:
                returns |= {menu.start('back') for menu in menus}
        held = list(re.finditer(_HELD, home, re.DOTALL))
        if len(held) != 1:
            returns = set()
        _CACHE[header] = (frozenset(returns), 0xFF00 | held[0]['held'][0] if returns else None)
    return _CACHE[header]


def input_wait(memory, sp):
    """True while the game waits for a button it would read as new: a continue-only text prompt or a
    menu's input loop, with every button up at its last joypad read.

    ``memory`` is raw emulator memory and ``sp`` the CPU stack pointer.
    """
    if not 0xC000 <= sp < 0xE000:
        return False
    memory = getattr(memory, 'raw', memory)
    keep = getattr(memory, 'cartridge_memo', None)
    returns, held = keep(_waits) if keep else _waits(memory)
    if not returns or memory[held]:
        return False
    return not returns.isdisjoint(stack_words(memory, sp))
