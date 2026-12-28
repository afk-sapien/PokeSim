"""The rewinding state of an adventure as its newest autosave keeps it, read from files alone.

A tool that watches a running adventure reads it here, without opening the adventure's store.
"""
from pathlib import Path

from ..checkpoints import read_manifest


def newest(states):
    """The newest autosave's manifest, or None. The running adventure prunes its autosaves, so one that
    goes before it is read gives way to the next."""
    saves = sorted((path for path in Path(states).glob('auto-v1-*.json') if path.stem[8:].isdecimal()),
                   key=lambda path: int(path.stem[8:]), reverse=True)
    for path in saves:
        try:
            manifest = read_manifest(path)
        except (OSError, EOFError, ValueError):
            continue
        if isinstance(manifest, dict):
            return manifest
    return None
