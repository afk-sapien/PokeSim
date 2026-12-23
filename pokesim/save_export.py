"""Export current progress through the cartridge's own Save menu on a private clone.

Core saves and verifies the result (``pokecore.gen1_save``). PokeSim adds the checks that
belong to a running adventure.
"""
import logging
import zlib

from pokecore.gen1_save import export, verify

from .checkpoints import open_state
from .ram import read_snapshot
from .screen import Screen

__all__ = ['capture', 'export', 'export_stopped', 'verify']
log = logging.getLogger(__name__)


def export_stopped(emu, make):
    """What ``make`` returns for a stopped adventure's newest save the cartridge can save from.

    The files are only read. The cartridge cannot save in a battle or dialogue, so an older save
    stands in for a newest one made there, but never one from before the last trade or reward.
    """
    if emu.store.get('trade_hold'):
        raise ValueError('This adventure has a trade to finish. Start it, then download its save.')
    for path in reversed(emu.store.autosaves()):
        try:
            metadata = emu.store.checkpoint_metadata(path)
            if not metadata or metadata.get('rom_sha1') != emu.rom_sha1 or emu._behind_barrier(metadata):
                continue
            with open_state(path) as handle:
                state = handle.read()
            return make(state)
        except (ValueError, OSError, EOFError, zlib.error) as error:
            log.info('no export from %s: %s', path.name, error)
    raise ValueError('No save has the trainer walking, outside battles and dialogue. '
                     'Start the adventure and download while it runs.')


def capture(emu):
    """Called on the live emulator thread. No input or game memory is changed."""
    if emu.store.get('trade_hold'):
        raise ValueError('Wait for the trade to finish before exporting a save.')
    snapshot = read_snapshot(emu.pb.memory, emu.frame)
    if (not snapshot.valid or not snapshot.started or not snapshot.party
            or snapshot.in_battle or Screen(emu.pb.memory).kind(snapshot) not in ('overworld', 'pause')):
        raise ValueError('Export is available outside battles and dialogue. Try again when the trainer is walking.')
    return emu._state_bytes()
