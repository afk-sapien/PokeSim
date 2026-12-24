"""The moves Red, Blue and Yellow give their gym leaders, on small synthetic tables."""
from types import SimpleNamespace

import pytest

from pokecore import romdata
from pokecore.romdata import gen1

PARTY = {'party': [{'level': 10, 'species': 1}] * 5}
TRAINERS = {key: PARTY for key in gen1.LEADERS}


def tables(raw, **fields):
    """A ROM of ``raw`` alone, and the layout that finds its table at 0."""
    return bytes(raw), SimpleNamespace(**{'lone_moves': None, 'special_trainer_moves': None, 'trainers': len(raw),
                                          **fields})


@pytest.fixture(autouse=True)
def parties(monkeypatch):
    monkeypatch.setattr(gen1, 'trainers', lambda rom, layout: TRAINERS)


def test_red_and_blue_give_each_leader_one_move_in_the_third_slot():
    rom, layout = tables([value for row in range(8) for value in (row % 5, 100 + row)], lone_moves=0)
    found = gen1.leader_moves(rom, layout)
    assert found == {key: [[row % 5, 2, 100 + row]] for row, key in enumerate(gen1.LEADERS)}


def test_yellow_names_the_member_and_the_slot_and_only_leaders_are_kept():
    rom, layout = tables([34, 1, 2, 3, 117, 2, 4, 20, 0, 25, 1, 1, 1, 33, 0, 29, 3, 5, 1, 89, 0, 255],
                         special_trainer_moves=0)
    assert gen1.leader_moves(rom, layout) == {'34:1': [[1, 2, 117], [1, 3, 20]], '29:3': [[4, 0, 89]]}


@pytest.mark.parametrize('raw', [
    [34, 1, 2, 3, 117, 0],                # no end before the parties
    [34, 1, 2, 3, 117],                   # a record cut short
    [34, 1, 2, 5, 117, 0, 255],           # no fifth move slot
    [34, 1, 6, 3, 117, 0, 255],           # no sixth member in this party
    [34, 1, 2, 3, 200, 0, 255],           # no such move
])
def test_a_table_that_makes_no_sense_is_refused(raw):
    rom, layout = tables(raw, special_trainer_moves=0)
    with pytest.raises(ValueError, match='leader moves'):
        gen1.leader_moves(rom, layout)


def test_a_generation_two_cartridge_has_no_such_table():
    with pytest.raises(ValueError, match='leader moves'):
        gen1.leader_moves(b'', romdata.LAYOUTS['gold'])
