"""The manifest every checkpoint writer puts beside a save state.

The application's autosaves, the named saves before a rewind or restart and the headless runs' saves all
carry it. A trace segment links the one its start state was saved with, or carries it in its header when
there is none, so a replay reads the same fields from any of them. ``write_checkpoint`` adds the format and the checksum of the bytes on disk.
"""
from __future__ import annotations

from pokecore.emulator_state import checkpoint_metadata

from .. import __version__, config


def checkpoint_manifest(policy, *, rom_sha1, frame, rom_sha256=None, generation=1, pb=None, policy_name=None,
                        run_memory=None, play_clock=None, store=None, legendary_recovery=None, history=None,
                        store_rows=None):
    """The manifest for the game as it is now.

    ``rom_sha1`` names the clean cartridge and ``rom_sha256`` the bytes the emulator booted, which differ
    from the clean file's on a patched adventure. Gen II saves with the clock locked to game time, so it
    passes the emulator ``pb``, the lock goes into the manifest and Core leaves off the legacy PyBoy tag.
    The optional parts are left out when a writer has none.
    """
    manifest = {'app_version': __version__}
    if generation == 2:
        # Imported here, so a Red, Blue or Yellow process never loads the Gen II package.
        from pokecore.gen2.clock import clock_elapsed, clock_lock_state
        lock = clock_lock_state(pb)
        manifest.update(checkpoint_metadata(rtc_clock=lock), rtc_clock=lock, generation=2)
    else:
        manifest.update(checkpoint_metadata())
    manifest['rom_sha1'] = rom_sha1
    if rom_sha256 is not None:
        manifest['rom_sha256'] = rom_sha256
    manifest.update(frame=frame, policy=policy_name or config.POLICY, policy_state=policy.state_dict(),
                    run_memory=run_memory.to_dict() if run_memory is not None else {})
    if play_clock is not None:
        manifest['play_clock'] = play_clock.state_dict()
    if store is not None:
        manifest['trade_id'] = store.get('trade_barrier')
        manifest['reward_id'] = store.get('custom-reward-barrier-v1')
    if legendary_recovery is not None:
        manifest['legendary_recovery'] = legendary_recovery.state_dict()
    # A headless run's store rows (store_observe.rows), which its first load takes.
    if store_rows is not None:
        manifest['store_rows'] = store_rows
    if generation == 2:
        manifest.update(gen2_history=history, rtc_elapsed=clock_elapsed(pb),
                        settled=policy.menu is None and not getattr(policy, 'backing_out', False))
    return manifest
