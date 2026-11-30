"""Red, Blue and Yellow Day Care addresses against the pret symbol files in docs/validation/gen1-symbols.json."""
import json
from pathlib import Path

import pytest

from pokecore import gen1, yellow
from pokecore.cartridges import BLUE_SHA1, RED_SHA1
from pokecore.gen1_link_metadata import BUILDS, YELLOW_SHA1

SYMBOLS = json.loads((Path(__file__).resolve().parents[1] / 'docs/validation/gen1-symbols.json')
                     .read_text(encoding='utf-8'))
DAY_CARE = {'wDayCareInUse': gen1.W_DAY_CARE_IN_USE, 'wDayCareMonName': gen1.W_DAY_CARE_MON_NAME,
            'wDayCareMonOT': gen1.W_DAY_CARE_MON_OT, 'wDayCareMon': gen1.W_DAY_CARE_MON}


def recorded(symbols):
    sites = SYMBOLS[symbols]['addresses']
    return {name: tuple(int(part, 16) for part in sites[name].split(':')) for name in DAY_CARE}


@pytest.mark.parametrize('symbols, sha1', [('pokered.sym', RED_SHA1), ('pokeblue.sym', BLUE_SHA1)])
def test_red_and_blue_day_care_addresses_match_the_symbol_files(symbols, sha1):
    assert {name: (0, address) for name, address in DAY_CARE.items()} == recorded(symbols)
    assert {name: BUILDS[sha1]['symbols'][name] for name in DAY_CARE} == recorded(symbols)


def test_yellow_day_care_addresses_match_the_symbol_file():
    # Yellow RAM is read through the Red layout, so its verified table keeps the Red addresses.
    assert {name: (0, yellow.address(address)) for name, address in DAY_CARE.items()} == recorded('pokeyellow.sym')
    assert {name: BUILDS[YELLOW_SHA1]['symbols'][name] for name in DAY_CARE} == recorded('pokered.sym')
