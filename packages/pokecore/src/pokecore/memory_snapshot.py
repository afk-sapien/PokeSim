"""A per-step memory snapshot for Core emulators.

Each small read through the binding costs a native call, so WRAM and cartridge RAM banks are
copied whole on first use and served from the copy.

The copy must never be stale. Every public emulator method outside READ_ONLY and every memory
write bumps a counter, before and after it runs, and a copy taken under an older counter is
discarded. While such a call runs, for example in a hook callback during a tick, reads go to the
live machine and nothing is kept.
"""
from __future__ import annotations

import functools
import operator

# Methods that never change emulated memory. Any other, a new one too, invalidates the snapshot.
READ_ONLY = frozenset({
    'audio_samples', 'checkpoint', 'clock_control_available', 'clock_lock_state', 'clock_locked',
    'clock_now', 'export_rtc', 'has_rtc', 'profiling_counters', 'rtc_registers', 'rtc_state', 'save',
    'save_state', 'screenshot', 'sequence_progress', 'set_emulation_speed', 'symbol_lookup',
})

WRAM, SRAM, VIEW = 0, 1, 2
VIEW_START, VIEW_STOP = 0xC000, 0xE000
_ERRORS = (ValueError, TypeError, OverflowError, IndexError, RuntimeError)


def _view_range(key):
    """(start, stop, single) when ``key`` is an unbanked read inside the WRAM view, else None."""
    if isinstance(key, slice):
        if key.step not in (None, 1) or key.start is None or key.stop is None:
            return None
        try:
            start, stop = operator.index(key.start), operator.index(key.stop)
        except TypeError:
            return None
        if VIEW_START <= start < stop <= VIEW_STOP:
            return start, stop, False
        return None
    if type(key) is int and VIEW_START <= key < VIEW_STOP:
        return key, key + 1, True
    return None


def snapshot_memory_class(base):
    class SnapshotMemory(base):
        def __init__(self, owner):
            super().__init__(owner)
            self._banks = (None, {})
            # (the counter it was copied under, the unbanked view)
            self._view = (None, b'')
            self._memo = (None, {})

        def __setitem__(self, key, value):
            owner = self._owner
            owner._generation += 1
            try:
                super().__setitem__(key, value)
            finally:
                owner._generation += 1

        def _block(self, key, read):
            """The block for ``key``, read once per counter value, or None during a mutating call."""
            owner = self._owner
            if owner._busy:
                return None
            generation = owner._generation
            captured, banks = self._banks
            if captured != generation:
                banks = {}
                self._banks = (generation, banks)
            block = banks.get(key)
            if block is None:
                try:
                    block = read()
                except _ERRORS:
                    return None
                if owner._generation != generation or owner._busy:
                    return None
                banks[key] = block
            return block

        def _bank_bytes(self, bank, start, stop):
            read = getattr(super(), 'read_bank_bytes', None)
            if read is not None:
                return bytes(read(bank, start, stop))
            # bytearray() converts the list of ints about three times faster than bytes().
            return bytes(bytearray(super().__getitem__((bank, slice(start, stop)))))

        def snapshot_window(self, bank, address, size):
            """Bytes of ``bank`` from the snapshot, or None when the caller must read live memory."""
            end = address + size
            if 0xC000 <= address and end <= 0xE000 and address >> 12 == (end - 1) >> 12:
                kind, start, offset = WRAM, address & 0xF000, address & 0xFFF
            elif 0xA000 <= address and end <= 0xC000:
                kind, start, offset = SRAM, 0xA000, address - 0xA000
            else:
                return None
            stop = start + (0x1000 if kind == WRAM else 0x2000)
            key = (kind, bank) if start != 0xC000 else (kind, bank, start)
            block = self._block(key, lambda: self._bank_bytes(bank, start, stop))
            return None if block is None else block[offset:offset + size]

        def snapshot_view(self, start, stop):
            """Unbanked bytes ``start .. stop`` inside 0xC000-0xDFFF from the snapshot, or None."""
            if not VIEW_START <= start <= stop <= VIEW_STOP:
                return None
            live = super().read_bytes
            block = self._block((VIEW, None), lambda: bytes(live(VIEW_START, VIEW_STOP)))
            if block is None:
                return None
            self._view = (self._owner._generation, block)
            return block[start - VIEW_START:stop - VIEW_START]

        def snapshot_memo(self, key, compute):
            """``compute()``, kept under ``key`` until the machine next changes.

            ``compute`` must depend only on this machine's memory, and the caller must not change
            the value it returns.
            """
            owner = self._owner
            if owner._busy:
                return compute()
            generation = owner._generation
            captured, memo = self._memo
            if captured != generation:
                memo = {}
                self._memo = (generation, memo)
            elif key in memo:
                return memo[key]
            value = compute()
            if owner._generation == generation and not owner._busy:
                memo[key] = value
            return value

        def __getitem__(self, key):
            # The fast path for most reads.
            owner = self._owner
            if type(key) is int and not owner._busy:
                generation, view = self._view
                if generation == owner._generation and VIEW_START <= key < VIEW_STOP:
                    return view[key - VIEW_START]
            selected = _view_range(key)
            if selected is not None:
                start, stop, single = selected
                block = self.snapshot_view(start, stop)
                if block is not None:
                    return block[0] if single else list(block)
            return super().__getitem__(key)

        def read_bytes(self, start, stop):
            try:
                start, stop = operator.index(start), operator.index(stop)
            except TypeError:
                return super().read_bytes(start, stop)
            block = self.snapshot_view(start, stop)
            return block if block is not None else super().read_bytes(start, stop)

    SnapshotMemory.__qualname__ = SnapshotMemory.__name__ = f'Snapshot{base.__name__}'
    return SnapshotMemory


def _mutating(function):
    @functools.wraps(function)
    def call(self, *args, **kwargs):
        self._generation += 1
        self._busy += 1
        try:
            return function(self, *args, **kwargs)
        finally:
            self._busy -= 1
            self._generation += 1
    return call


@functools.cache
def snapshot_emulator(base):
    """A subclass of ``base`` (a Core Emulator class) that reads memory from a per-step snapshot."""
    from .emulator import Memory

    memory_class = snapshot_memory_class(Memory)

    def __init__(self, *args, **kwargs):
        self._generation = 0
        self._busy = 1
        try:
            base.__init__(self, *args, **kwargs)
        finally:
            self._busy = 0
        self.memory = memory_class(self)

    namespace = {'__init__': __init__, '__doc__': base.__doc__, '__module__': __name__}
    for klass in reversed(base.__mro__[:-1]):
        for name, value in vars(klass).items():
            if name.startswith('_') or name in READ_ONLY or not callable(value) \
                    or isinstance(value, (type, staticmethod, classmethod)):
                continue
            namespace[name] = _mutating(value)
    return type(f'Snapshot{base.__name__}', (base,), namespace)
