"""What frees a single game that an exchange of the removed pair trading left on hold, in each phase it can be in."""
import json
import os
from unittest.mock import Mock

import pytest

from pokesim.emulator import Emulator
from pokesim.store import Store

TID, OLDER = '200', '100'
SOURCE, OUTPUT = 'auto-v1-1.state', f'auto-v1-trade-{TID}.state'
# What the store holds in each phase: the hold's phase, whether the exchanged save is there, and the last journaled exchange.
PHASES = {
    'preparing': ('preparing', False, None),
    'prepared': ('prepared', False, None),
    'published': ('prepared', True, None),
    'published, traded before': ('prepared', True, OLDER),
    'journaled': ('prepared', True, TID),
    'loaded': ('loaded', True, TID),
}


@pytest.fixture
def held(tmp_path):
    """A held game in the asked phase, whose loads are recorded in ``loaded``."""
    stores = []

    def build(name):
        phase, published, barrier = PHASES[name]
        emu = Emulator.__new__(Emulator)
        emu.store = Store(tmp_path)
        stores.append(emu.store)
        emu.paused, emu.frame, emu.policy, emu.loaded = True, 10, Mock(), []
        for age, (file, trade) in enumerate([(SOURCE, OLDER if barrier else None), (OUTPUT, TID)][:1 + published]):
            path = emu.store.states / file
            path.write_bytes(b'save')
            path.with_suffix('.json').write_text(json.dumps({'trade_id': trade, 'frame': 10}), encoding='utf-8')
            os.utime(path, (1000 + age, 1000 + age))
        if barrier:
            emu.store.set('trade_barrier', barrier)
        emu.store.set('trade_hold', {'id': TID, 'source': None if phase == 'preparing' else SOURCE, 'phase': phase})
        emu._load_state_file = lambda path: emu.loaded.append(path.name)
        return emu
    yield build
    for store in stores:
        store.close()


@pytest.mark.parametrize('phase', ['preparing', 'prepared'])
def test_abort_frees_a_game_before_its_exchanged_save_arrives(held, phase):
    emu = held(phase)
    assert emu._trade('abort', TID)['phase'] == 'released'
    assert emu.loaded == [SOURCE] and emu.store.get('trade_hold') is None and not emu.paused


@pytest.mark.parametrize('phase', ['published', 'published, traded before'])
def test_abort_is_refused_once_the_exchanged_save_is_there(held, phase):
    """The other game may have committed by then, and freeing this one alone would double one Pokémon and lose the other."""
    emu = held(phase)
    hold = emu.store.get('trade_hold')
    with pytest.raises(ValueError, match='0.7.18'):
        emu._trade('abort', TID)
    assert emu.store.get('trade_hold') == hold and emu.paused and emu.loaded == []


@pytest.mark.parametrize('phase', ['journaled', 'loaded'])
def test_abort_is_refused_after_the_exchange_was_journaled(held, phase):
    emu = held(phase)
    with pytest.raises(ValueError, match='committed exchange'):
        emu._trade('abort', TID)
    assert emu.store.get('trade_hold') and emu.paused and emu.loaded == []


def test_load_then_release_finishes_a_journaled_exchange(held):
    emu = held('journaled')
    with pytest.raises(ValueError, match='has not loaded'):
        emu._trade('release', TID)
    assert emu._trade('load', TID)['phase'] == 'loaded' and emu._trade('load', TID)['phase'] == 'loaded'
    assert emu.loaded == [OUTPUT] and emu.paused
    assert emu._trade('release', TID)['phase'] == 'released'
    assert emu.store.get('trade_hold') is None and not emu.paused


def test_release_finishes_a_loaded_exchange_without_another_load(held):
    emu = held('loaded')
    assert emu._trade('release', TID)['phase'] == 'released'
    assert emu.loaded == [] and emu.store.get('trade_hold') is None and not emu.paused


@pytest.mark.parametrize('phase', ['preparing', 'prepared', 'published', 'published, traded before'])
def test_nothing_loads_or_releases_an_exchange_that_was_not_journaled(held, phase):
    emu = held(phase)
    for action, why in (('load', 'not ready'), ('release', 'has not loaded')):
        with pytest.raises(ValueError, match=why):
            emu._trade(action, TID)
    assert emu.store.get('trade_hold') and emu.paused and emu.loaded == []


@pytest.mark.parametrize('action', ['abort', 'load', 'release'])
def test_another_exchange_frees_nothing(held, action):
    emu = held('prepared')
    with pytest.raises(ValueError, match='Another exchange'):
        emu._trade(action, '201')
    assert emu.store.get('trade_hold') and emu.paused
