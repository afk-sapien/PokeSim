"""The live picture a link worker shows of each side while a trade runs."""
from __future__ import annotations

import os
from pathlib import Path


def publish(directory, prefix, data):
    """Write ``<prefix>.jpg`` in ``directory`` whole. Returns whether this frame went out."""
    directory = Path(directory)
    pending = directory / f'.{prefix}.jpg.pending'
    pending.write_bytes(data)
    os.replace(pending, directory / f'{prefix}.jpg')
    return True
