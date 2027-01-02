"""Which box slots Bill's PC list can reach when a nickname holds a text command.

A traded nickname can carry a text command (pret/pokered home/text.asm) that stops the list there.
With the stack pointer Core picks past all nine commands. Without it:

- Red and Blue: the slots at or past a name with a GEN1_BREAKS command cannot be picked.
- Yellow: no slot in that box can.
- Gen II: any of the nine commands is taken to stop the whole box.

A refused pick never takes the wrong Pokémon. The guard only stops the run from asking forever.
"""
TEXT_COMMANDS = frozenset({0x00, 0x49, 0x4B, 0x4C, 0x51, 0x55, 0x57, 0x58, 0x5F})
GEN1_BREAKS = frozenset({0x49, 0x4B, 0x51, 0x55, 0x58})
GEN2_BREAKS = TEXT_COMMANDS
TERMINATOR = 0x50
NAME = 11


def stops(name, breaks):
    for value in name:
        if value == TERMINATOR:
            return False
        if value in breaks:
            return True
    return False


def first_stop(names, breaks):
    for index in range(len(names) // NAME):
        if stops(names[index * NAME:(index + 1) * NAME], breaks):
            return index
    return None


def gen1_unlisted(names, count, yellow):
    stop = first_stop(bytes(names[:count * NAME]), GEN1_BREAKS)
    if stop is None:
        return range(0)
    return range(count) if yellow else range(stop, count)


def gen2_unlisted(stored, box):
    return any(mon.box == box and stops(getattr(mon, 'nick_bytes', b'') or b'', GEN2_BREAKS) for mon in stored)


def guarded(snapshot, sp):
    """The (box, position) slots a Gen I pick must avoid."""
    if sp is not None:
        return frozenset()
    return frozenset(getattr(snapshot, 'unlisted', ()) or ())
