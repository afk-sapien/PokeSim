"""Replay work for the replay pool tests.

It imports nothing heavy. A pool process started by spawn, as on macOS and Windows, imports the module that holds
its work, and one that imports pokesim takes longer than the 2 s limit these tests give a replay.
"""
import time
from pathlib import Path


def hangs(folder):
    """Hang on the 'stuck' folder, take 0.3 s on a 'quick' one, and return the folder's name."""
    if Path(folder).name == 'stuck':
        time.sleep(120)
    if Path(folder).name.startswith('quick'):
        time.sleep(0.3)
    return Path(folder).name
