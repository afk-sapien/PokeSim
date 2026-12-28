"""The live picture a link worker shows of each side while a trade runs."""
from __future__ import annotations

import io
import os
from pathlib import Path


def publish_screen(directory, prefix, pb):
    """Publish the screen of ``pb``. Returns the picture's path."""
    image = io.BytesIO()
    pb.screen.image.convert('RGB').save(image, format='JPEG', quality=80)
    publish(directory, prefix, image.getvalue())
    return str((Path(directory) / f'{prefix}.jpg').resolve())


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
