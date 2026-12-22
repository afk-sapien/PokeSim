"""Gen II Battle Power is rated from the adventure's own cartridge data."""
import os
import pytest

from pokecore.gen2.battle_power import battle_power, hidden_power
from pokesim.gen2.web import live_party, live_status
from pokesim.statistics import highlights

TYPES = {'NORMAL': 0, 'FIGHTING': 1, 'FLYING': 2, 'POISON': 3, 'GROUND': 4, 'ROCK': 5, 'BUG': 7,
         'GHOST': 8, 'STEEL': 9, 'FIRE': 20, 'WATER': 21, 'GRASS': 22, 'ELECTRIC': 23,
         'PSYCHIC_TYPE': 24, 'ICE': 25, 'DRAGON': 26, 'DARK': 27}


def move(name, effect, power, kind, accuracy=100):
    return {'name': name.title(), 'constant': name, 'effect': effect, 'power': power,
            'type': TYPES[kind], 'accuracy': accuracy}


class Data:
    """Hashable by identity like the real GameData."""
    def __init__(self, **fields):
        self.__dict__.update(fields)


DATA = Data(
    types=TYPES,
    species={154: {'dex': 154, 'name': 'Meganium', 'stats': [80, 82, 100, 80, 83, 100], 'types': [22, 22]},
             208: {'dex': 208, 'name': 'Steelix', 'stats': [75, 85, 200, 30, 55, 65], 'types': [9, 4]},
             19: {'dex': 19, 'name': 'Rattata', 'stats': [30, 56, 35, 72, 25, 35], 'types': [0, 0]}},
    moves={33: move('TACKLE', 'EFFECT_NORMAL_HIT', 35, 'NORMAL', 95),
           76: move('SOLARBEAM', 'EFFECT_SOLARBEAM', 120, 'GRASS'),
           75: move('RAZOR_LEAF', 'EFFECT_NORMAL_HIT', 55, 'GRASS', 95),
           231: move('IRON_TAIL', 'EFFECT_DEFENSE_DOWN_HIT', 100, 'STEEL', 75),
           237: move('HIDDEN_POWER', 'EFFECT_HIDDEN_POWER', 1, 'NORMAL'),
           235: move('SYNTHESIS', 'EFFECT_SYNTHESIS', 0, 'GRASS'),
           68: move('COUNTER', 'EFFECT_COUNTER', 1, 'FIGHTING')},
    matchups={(22, 22): 0.5, (22, 21): 2, (22, 9): 0.5, (22, 4): 2, (0, 8): 0, (0, 9): 0.5,
              (9, 9): 0.5, (9, 5): 2, (9, 25): 2, (20, 22): 2, (20, 9): 2})


def meganium(**changes):
    return {'species': 154, 'level': 100, 'dvs': [5, 4, 11, 12, 5], 'stat_exp': [65535] * 5,
            'moves': [70, 15, 231, 76], 'friendship': 255, 'egg': False, **changes}


def test_live_status_rates_gen2_party_and_pc_with_cartridge_moves():
    # Strength and Cut are missing from this fixture's table, so they are unknown, not zero.
    party = meganium(moves=[33, 231, 76, 75])
    stored = {**party, 'box': 3, 'position': 1}
    game = {'party': [party], 'storage': {'pokemon': [stored]}, 'dex_owned': [154]}
    status = live_status(game, {}, data=DATA)
    value = battle_power(party, DATA)
    assert isinstance(value, int) and value > 0
    assert status['party'][0]['battle_power'] == value
    assert status['storage']['pokemon'][0]['battle_power'] == value
    assert live_status(game, {})['party'][0]['battle_power'] is None

    best = highlights(game, (lambda mon: battle_power(mon, DATA), lambda mon: None), DATA.species)
    assert best['battle']['value'] == value and best['battle']['dex'] == 154 and best['dvs'] is None


def test_gen2_collection_sums_battle_power_and_keeps_each_types_best_answer():
    from types import SimpleNamespace
    from pokecore.gen2 import type_powers
    from pokesim.gen2.statistics import collection
    data = Data(**{**vars(DATA), 'type_names': {value: name.removesuffix('_TYPE').title()
                                                for name, value in TYPES.items()}})
    moves = ([33, 231, 76, 75], [33], [70])  # Strength is missing from this fixture's table.

    def held(mon):
        return SimpleNamespace(**mon, stats=(1,) * 6)
    snapshot = SimpleNamespace(party=tuple(held(meganium(moves=known)) for known in moves),
                               stored=(held(meganium(egg=True)),), data=data)
    gauges = collection(snapshot)
    rated = [meganium(moves=known) for known in moves[:2]]
    assert gauges['strongest_six_battle_power'] == gauges['best_thirty_battle_power'] == sum(
        battle_power(mon, data) for mon in rated)
    assert gauges['type_power'] == {name: max(type_powers(mon, data)[index] for mon in rated)
                                    for index, name in enumerate(['Normal', 'Ground', 'Steel', 'Grass'])}
    assert collection(SimpleNamespace(**{**vars(snapshot), 'data': None}))['type_power'] is None
    # Like the live table, the history leaves out the Day Care.
    inside = SimpleNamespace(**{**vars(snapshot), 'daycare': (held(meganium(level=100)), None)})
    assert collection(inside) == gauges


def test_gen2_live_party_carries_the_pc_detail_battle_and_hidden_power():
    party = meganium(moves=[33, 231, 76, 237])
    pc = live_status({'party': [party], 'dex_owned': [154]}, {}, data=DATA)['party'][0]
    live = live_party([party], DATA)[0]
    assert live == pc and live['battle_power'] > 0 and live['hidden_power']['power'] > 0


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_real_gen2_data_rates_every_species(version):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokesim.gen2.data import GameData
    data = GameData.load(directory, version)
    for species, row in data.species.items():
        moves = [mid for _, mid in row['learnset']][-4:]
        mon = {'species': species, 'level': 50, 'dvs': [15] * 5, 'stat_exp': [0] * 5, 'moves': moves}
        assert battle_power(mon, data) is not None, row['name']
    starter = {'species': 154, 'level': 100, 'dvs': [5, 4, 11, 12, 5], 'stat_exp': [65535] * 5,
               'moves': [70, 15, 231, 76], 'friendship': 255}
    assert battle_power(starter, data) > 1000


# Species, levels, moves and friendship held on a deep Crystal adventure, with seeded DVs and stat experience,
# and the Battle Power each had before pokecore 0.14.2 split the per-type outcomes out of it.
CRYSTAL_SAMPLE = (
    (149, 61, (14, 6, 11, 6, 9), (29819, 35595, 24902, 17997, 8301), (21, 17, 200, 245), 123, 1218),
    (120, 100, (6, 6, 12, 0, 2), (18304, 6720, 55418, 44222, 13023), (56, 250, 61, 129), 178, 1022),
    (196, 71, (2, 7, 1, 0, 1), (39001, 63715, 48061, 28484, 8254), (33, 98, 44, 36), 26, 575),
    (110, 40, (8, 6, 13, 10, 1), (11561, 18024, 44265, 3716, 58250), (33, 123, 124, 108), 49, 356),
    (232, 25, (12, 11, 9, 15, 12), (26994, 27135, 37502, 5616, 65440), (45, 111, 175, 31), 112, 156),
    (212, 100, (10, 2, 5, 0, 4), (32186, 23066, 45387, 46971, 46394), (163, 104, 232, 228), 60, 1343),
    (169, 70, (7, 12, 12, 8, 12), (9565, 60501, 538, 61958, 17203), (114, 44, 109, 17), 216, 962),
    (127, 40, (11, 11, 13, 9, 1), (49680, 62306, 55812, 18126, 16361), (11, 70, 20, 66), 90, 472),
    (242, 100, (10, 2, 4, 8, 1), (39092, 31506, 45048, 4386, 18400), (107, 111, 113, 38), 97, 458),
    (191, 100, (5, 4, 15, 0, 1), (11661, 1907, 52991, 3663, 25189), (71, 202, 72, 241), 12, 240),
    (201, 10, (7, 5, 1, 2, 11), (52303, 27184, 62262, 24056, 44295), (237, 0, 0, 0), 124, 42),
    (97, 30, (8, 13, 12, 8, 14), (5563, 63121, 15473, 11072, 19737), (1, 29, 50, 93), 14, 248),
)


def test_real_crystal_data_keeps_battle_power_and_averages_the_type_outcomes():
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    from pokecore.gen2 import reference_types, type_powers
    from pokesim.gen2.data import GameData
    data = GameData.load(directory, 'crystal')
    for species, level, dvs, training, moves, friendship, power in CRYSTAL_SAMPLE:
        mon = {'species': species, 'level': level, 'dvs': list(dvs), 'stat_exp': list(training),
               'moves': list(moves), 'friendship': friendship}
        assert battle_power(mon, data) == power
        typed = type_powers(mon, data)
        assert len(typed) == len(reference_types(data)) and min(typed) <= power <= max(typed)


def test_the_app_builds_its_status_on_cores(monkeypatch):
    # Core kept its own copy of this builder, which drifted: no Hidden Power and no Pokédex plan.
    from pokecore.gen2 import status
    from pokesim.gen2 import web
    calls = []
    monkeypatch.setattr(status, 'live_status', lambda *args, **kwargs: calls.append(kwargs) or {'plan': ['kept']})
    assert web.live_status({'party': []}, {}, data=None) == {'plan': ['kept']}
    assert calls[0]['rate']({'species': 1}) == web.rate({'species': 1}, None)
