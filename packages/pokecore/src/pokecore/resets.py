"""Direct Gen I memory writes for setup, not for agents.

Call only while the emulator is paused or under its exclusive simulation lock.
"""
from dataclasses import dataclass

from .gen1 import W_CUR_MAP, W_IS_IN_BATTLE
from .gen1_ui import read_screen


@dataclass(frozen=True)
class Flag:
    base: int
    bit: int

    def __post_init__(self):
        if (type(self.base) is not int or type(self.bit) is not int or self.bit < 0
                or not 0xC000 <= self.base <= self.address < 0xE000):
            raise ValueError('Flag must reference a bit in WRAM')

    @property
    def address(self):
        return self.base + self.bit // 8

    @property
    def mask(self):
        return 1 << (self.bit % 8)


@dataclass(frozen=True)
class Change:
    address: int
    before: int
    after: int


def update_flags(memory, changes):
    """Apply (flag, bool) pairs together. Return changed bytes.

    On a write failure, try to restore every affected byte and re-raise.
    """
    requested = {}
    for flag, value in changes:
        if not isinstance(flag, Flag) or type(value) is not bool:
            raise ValueError('Changes must be pairs of Flag and bool')
        key = (flag.address, flag.mask)
        if key in requested and requested[key] != value:
            raise ValueError('Conflicting values for one flag')
        requested[key] = value
    before = {address: memory[address] for address, _ in requested}
    after = dict(before)
    for (address, mask), value in requested.items():
        after[address] = after[address] | mask if value else after[address] & ~mask
    receipt = tuple(Change(address, value, after[address]) for address, value in before.items() if value != after[address])
    attempted = []
    try:
        for change in receipt:
            attempted.append(change)
            memory[change.address] = change.after
            if memory[change.address] != change.after:
                raise RuntimeError('Flag write did not persist')
    except Exception as error:
        for change in reversed(attempted):
            try:
                memory[change.address] = change.before
                if memory[change.address] != change.before:
                    raise RuntimeError('Rollback verification failed')
            except Exception as rollback_error:
                error.add_note(f'Could not restore address {change.address:#x}: {rollback_error}')
        raise
    return receipt


def reset_events(memory, flags, *, rooms):
    """Clear event flags while every room they affect is unloaded.

    The caller must check that no script runs and which cartridge it is.
    """
    rooms = tuple(rooms)
    flags = tuple(flags)
    if not rooms or any(type(room) is not int or not 0 <= room <= 255 for room in rooms):
        raise ValueError('Supply the affected map IDs')
    if not flags:
        raise ValueError('Supply at least one event flag')
    screen = read_screen(memory)
    if (memory[W_CUR_MAP] in rooms or memory[W_IS_IN_BATTLE] or screen['cursor']
            or screen['textbox'] or screen['pause'] or not memory[0xFF40] & 128
            or memory[0xFF47] in (0, 85, 170, 255)):
        raise ValueError('Reset requires an idle overworld outside the affected maps')
    return update_flags(memory, ((flag, False) for flag in flags))


def reset_encounter(memory, *, event, visibility, room):
    """Reopen a stationary encounter."""
    return reset_events(memory, (event, visibility), rooms=(room,))
