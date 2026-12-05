"""Replay work for the replay pool tests.

It imports nothing heavy. A pool process started by spawn, as on macOS and Windows, imports the module that holds
its work, and that time counts toward the limit the tests give a replay. One that imports pokesim took over 2 s.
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
