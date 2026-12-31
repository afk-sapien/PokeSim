"""With a Silph Scope the cartridge rolls a wild Pokémon of Pokémon Tower twice before its text. Only the second is met."""
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokecore.gen1 import W_CUR_MAP, W_ENEMY_DVS, W_ENEMY_MON, W_IS_IN_BATTLE, W_NUM_BAG_ITEMS
from pokesim import progress_events
from pokesim.shiny import BOX_CORNER, TEXT_BOX, ShinyTracker, status
from pokesim.store import Store
from pokesim.strategy_data import ITEMS, MAPS
from test_shiny_miss_row import begin, gen1_emulator, moved, rows, shiny

GASTLY, SHINY, PLAIN = 25, (0x2A, 0xAA), (0x12, 0x34)


@pytest.fixture
def tower(tmp_path, monkeypatch):
    met = []
    monkeypatch.setattr(progress_events, 'encounter', lambda store, species: met.append(species))
    memory = bytearray(0x10000)
    memory[W_CUR_MAP], memory[W_ENEMY_MON], memory[W_IS_IN_BATTLE] = MAPS['POKEMON_TOWER_4F'], GASTLY, 1
    memory[W_NUM_BAG_ITEMS:W_NUM_BAG_ITEMS + 4] = bytes((1, ITEMS['SILPH_SCOPE'], 1, 0xFF))
    with closing(Store(tmp_path)) as store:
        tracker = ShinyTracker(store, 'ea9bcae617fdf159b045185467ae58b2e4a48b9a')

        def roll(dvs, box):
            memory[W_ENEMY_DVS:W_ENEMY_DVS + 2] = bytes(dvs)
            memory[TEXT_BOX] = BOX_CORNER if box else 0
            tracker.encounter(SimpleNamespace(memory=memory))
        yield SimpleNamespace(memory=memory, tracker=tracker, roll=roll, met=met, seen=lambda: status(store)['seen'])


@pytest.mark.parametrize('first,second,seen', [(SHINY, PLAIN, 0), (PLAIN, SHINY, 1), (SHINY, SHINY, 1), (PLAIN, PLAIN, 0)])
def test_only_the_second_roll_is_a_battle_and_a_shiny(tower, first, second, seen):
    tower.roll(first, box=False)
    assert tower.tracker.replaced and not tower.met and tower.seen() == 0
    tower.roll(second, box=True)
    assert not tower.tracker.replaced and tower.met == [92] and tower.seen() == seen


@pytest.mark.parametrize('change', ['no scope', 'second floor', 'route'])
def test_the_one_roll_anywhere_else_counts(tower, change):
    if change == 'no scope':
        tower.memory[W_NUM_BAG_ITEMS + 1] = ITEMS['POKE_BALL']
    else:
        tower.memory[W_CUR_MAP] = MAPS['POKEMON_TOWER_2F' if change == 'second floor' else 'ROUTE_1']
    tower.roll(SHINY, box=False)
    assert not tower.tracker.replaced and tower.met == [92] and tower.seen() == 1


@pytest.mark.parametrize('second', [False, True])
def test_a_shiny_of_the_first_roll_alone_writes_no_row(second):
    emu, met = gen1_emulator(), shiny()
    emu.shiny_tracker = SimpleNamespace(replaced=True)
    emu._report_missed_shiny(begin(met))
    assert not emu._report_missed_shiny(met)
    emu.shiny_tracker.replaced = False
    emu._report_missed_shiny(replace(met, frame=met.frame + 240, enemy_shiny=second))
    over = replace(met, frame=met.frame + 900, in_battle=0, enemy_shiny=False)
    emu._report_missed_shiny(over)
    emu._report_missed_shiny(moved(over))
    assert len(rows(emu)) == second
