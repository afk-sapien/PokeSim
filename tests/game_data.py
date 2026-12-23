"""The generated Gen II game data the tests read, or a skip on a machine without it."""
import os

import pytest

from pokesim.gen2.data import GameData


def gen2_game(name):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, name)
