"""A phone call that rings while the player walks holds the pad, so the presses it ignores mark no walls."""
import os
from types import SimpleNamespace

import pytest
from pokecore.gen2.memory_map import symbols
from pokecore.gen2.state import script_running

from pokesim.gen2.navigation import Navigator

ROOM = 1


def data():
    maps = {ROOM: dict(constant='TEST_FIELD', width=8, height=8, collision=[0] * 64, objects=[],
                       connections=[], warps=[])}
    return SimpleNamespace(maps=maps, permissions=[0] * 256, events={}, items={}, map_ids={'TEST_FIELD': ROOM})


def look(frame):
    return SimpleNamespace(map=ROOM, x=3, y=4, badges=0, party=[], objects=(), frame=frame,
                           in_battle=False, event=lambda name: False)


def test_presses_during_a_ringing_call_mark_no_walls():
    nav = Navigator(data())
    nav.observe(look(0))
    for step, button in enumerate(('left', 'down', 'right', 'up'), 1):
        nav.issued(look(step * 32 - 32), button)
        nav.observe(look(step * 32), interrupted=True)
    assert nav.blocked == {}
    assert nav.local(look(128), [(1, 4)]) == ['left', 'left']


def test_a_press_into_a_wall_still_marks_it_once_the_call_ends():
    nav = Navigator(data())
    nav.observe(look(0))
    nav.issued(look(0), 'left')
    nav.observe(look(40))
    assert (ROOM, 2, 4) in nav.blocked


class Banked:
    """Banked memory holding one byte, read as ``memory[bank, start:stop]``."""

    def __init__(self, bank, address, value):
        self.bank, self.address, self.value = bank, address, value

    def __getitem__(self, key):
        bank, span = key
        return [self.value if (bank, address) == (self.bank, self.address) else 0
                for address in range(span.start, span.stop)]


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def game(request):
    from pokesim.gen2.data import GameData
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


# Each state in which the overworld reads no D-pad, by the byte that sets it. A script that waits on a trainer's
# walk or a delay clears wScriptFlags bit 2 and keeps its player event in wScriptRunning, and a step tried
# then blocked the tile ahead for 180 frames.
HOLDS = {'a script runs': ('wScriptFlags', 0b100), 'a script waits': ('wScriptRunning', 1)}


@pytest.mark.parametrize('hold', [None, *HOLDS])
def test_the_policy_marks_no_wall_while_a_script_holds_the_pad(game, monkeypatch, hold):
    from pokesim.runtime.policy import PolicyContext
    from test_gen2_battle_start import Cartridge, policy_on_route
    policy, snapshot, hunt, _ = policy_on_route(game, monkeypatch)
    policy.goal = hunt
    seen = []

    def observe(snapshot, interrupted=False):
        seen.append(interrupted)
        raise Observed
    policy.nav.observe = observe
    values = {'wMapWidth': 20}
    if hold:
        symbol, value = HOLDS[hold]
        values[symbol] = value
        snapshot.script_running = values.get('wScriptRunning', 0)
    with pytest.raises(Observed):
        policy.step(PolicyContext(snapshot, policy.clock, Cartridge(game, **values)))
    assert seen == [hold is not None]


class Observed(Exception):
    """Ends the step once the navigator has seen it."""


@pytest.mark.parametrize('version', ['gold', 'silver', 'crystal'])
def test_script_running_reads_the_engine_bit(version):
    bank, address = symbols(version)['wScriptFlags']
    assert not script_running(Banked(bank, address, 0), version)
    assert script_running(Banked(bank, address, 4), version)
    assert not script_running(Banked(bank, address, 3), version)
