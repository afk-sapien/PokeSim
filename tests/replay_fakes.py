"""Replay work for the replay pool tests.

Import nothing heavy here. A pool process started by spawn, as on macOS and Windows, imports this module, and
that time counts toward the limit the tests give a replay.
"""
import time
from pathlib import Path


def hangs(folder):
    if Path(folder).name == 'stuck':
        time.sleep(120)
    if Path(folder).name.startswith('quick'):
        time.sleep(0.3)
    return Path(folder).name
