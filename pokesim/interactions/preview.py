"""The live picture a link worker shows of each side while a trade runs."""
from __future__ import annotations

import os
from pathlib import Path


def publish(directory, prefix, data):
    """Write ``<prefix>.jpg`` in ``directory`` whole, or drop this frame. Returns whether it went out.

    The game page reads the picture ten times a second while the trade runs, and a virus scan may
    open each new file. Windows cannot replace a file another handle has open, and before #960 that
    refusal ended every trade there. The next frame follows a tenth of a second later, so a frame
    that cannot go out is dropped and the exchange goes on.
    """
    directory = Path(directory)
    pending = directory / f'.{prefix}.jpg.pending'
    try:
        pending.write_bytes(data)
        os.replace(pending, directory / f'{prefix}.jpg')
        return True
    except OSError:
        try:
            pending.unlink()
        except OSError:
            pass
        return False
