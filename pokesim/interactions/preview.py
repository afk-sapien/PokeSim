"""The live picture a link worker shows of each side while a trade runs."""
from __future__ import annotations

import os
from pathlib import Path


def publish(directory, prefix, data):
    """Write ``<prefix>.jpg`` whole, or drop this frame. Returns whether it went out.

    Windows cannot replace a file the page or a virus scan has open. That must never end the trade.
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
