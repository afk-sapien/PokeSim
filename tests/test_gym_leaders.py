"""The gym leaders the waits fight: the ace's own level and the moves on the run's cartridge."""
import logging
from types import SimpleNamespace

import pytest

from pokecore import cartridges, romdata
from pokesim import investment
from pokesim.planning import cost
from pokesim.policies import progression, team
from pokesim.strategy_data import MOVES, SPECIES
from test_yellow_start import run_yellow

ID = {data['name']: sid for sid, data in SPECIES.items()}
MOVE = {data['name']: mid for mid, data in MOVES.items()}
STARMIE = {'party': [{'level': 18, 'species': ID['STARYU']}, {'level': 21, 'species': ID['STARMIE']}]}


@pytest.fixture
def cartridge(monkeypatch, tmp_path):
    """Name a cartridge whose Misty holds ``rows``. A ValueError stands for a table that does not read."""
    def name(rows, party=STARMIE):
        def read(raw, version):
            if isinstance(rows, Exception):
                raise rows
            return rows
        rom = tmp_path / 'game.gb'
        rom.write_bytes(b'rom')
        monkeypatch.setattr(investment, '_cartridge', rom)
        monkeypatch.setattr(romdata, 'leader_moves', read)
        monkeypatch.setattr(cost, 'game_data', lambda path, version: SimpleNamespace(trainers={'35:1': party}))
        cost.gym_leaders.cache_clear()
    yield name
    cost.gym_leaders.cache_clear()


def test_a_leader_fights_with_the_moves_the_cartridge_writes(cartridge):
    before = team.foe(2, real=True).moves
    guessed = team.foe(2)
    cartridge({'35:1': [[1, 2, MOVE['BUBBLEBEAM']], [0, 0, MOVE['SURF']]]})
    moves = team.foe(2, real=True).moves
    assert team.foe(2) == guessed
    # Only the ace's own row counts, and it goes over the third move, not the last.
    assert moves[2] == MOVE['BUBBLEBEAM'] and MOVE['SURF'] not in moves
    assert [move for place, move in enumerate(moves) if place != 2] == [m for i, m in enumerate(before) if i != 2]


def test_the_ace_is_found_by_its_species_and_level_after_a_shuffle(cartridge, monkeypatch):
    party = {'party': [{'level': 21, 'species': ID['RATTATA']}, {'level': 21, 'species': ID['ONIX']}]}
    monkeypatch.setitem(team.OPPONENTS, 2, ('Misty', 'ONIX', 21))
    cartridge({'35:1': [[0, 2, MOVE['SURF']], [1, 2, MOVE['BUBBLEBEAM']]]}, party)
    foe = team.foe(2, real=True)
    assert foe.species == ID['ONIX'] and MOVE['BUBBLEBEAM'] in foe.moves and MOVE['SURF'] not in foe.moves


def test_blue_is_read_as_blue_though_it_plays_on_reds_game_data(cartridge, monkeypatch):
    cartridge({'35:1': []})
    asked = []
    monkeypatch.setattr(cartridges, 'identify', lambda raw: SimpleNamespace(version='blue'))
    monkeypatch.setattr(romdata, 'leader_moves', lambda raw, version: asked.append(version) or {})
    team.foe(2, real=True)
    assert asked == ['blue']


def test_a_table_that_does_not_read_leaves_the_level_up_moves_and_says_so_once(cartridge, caplog):
    before = team.foe(2, real=True).moves
    cartridge(ValueError('no sense'))
    with caplog.at_level(logging.WARNING):
        assert team.foe(2, real=True).moves == team.foe(2, real=True).moves == before
    assert [record.message.count('level-up moves') for record in caplog.records] == [1]


def test_below_the_limit_every_leader_and_the_league_keep_the_guessed_moves():
    assert team.OPPONENTS.keys() - team.GUESSED_MOVES.keys() == {260}
    assert {bit: MOVES[team.foe(bit).moves[-1]]['name'] for bit in team.GUESSED_MOVES} == team.GUESSED_MOVES


def test_a_wait_is_capped_over_the_aces_own_level():
    assert {bit: progression.real_ace(progression.BOSS_TABLE.row(key)) for bit, key, *_ in progression.GYMS} == {
        1: 14, 2: 21, 4: 24, 8: 29, 16: 43, 32: 43, 64: 47, 128: 50}


def test_yellows_waits_use_yellows_aces():
    out = run_yellow('''
        from pokesim.policies.progression import BOSS_TABLE, real_ace
        assert [real_ace(row) for row in BOSS_TABLE.rows if not row.league] == [12, 21, 28, 32, 50, 50, 54, 55]
        print('ok')
    ''')
    assert out.strip() == 'ok'
