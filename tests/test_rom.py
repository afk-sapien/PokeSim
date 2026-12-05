"""Smoke tests that need a ROM (skipped when none is configured)."""
import os
import hashlib
from pathlib import Path

import pytest

from pokesim.ram import read_snapshot

ROM = Path(os.environ.get("ROM_PATH", "roms/pokered.gb"))
pytestmark = pytest.mark.skipif(not ROM.exists(), reason="no ROM")


def test_boot_and_snapshot():
    from pokecore.emulator import Emulator as PyBoy
    pb = PyBoy(str(ROM), window="null", sound_emulated=False)
    try:
        pb.set_emulation_speed(0)
        assert pb.cartridge_title.startswith("POKEMON")
        pb.tick(300, render=False)
        s = read_snapshot(pb.memory, 300)
        assert s.map == 0 and not s.started and s.valid
        # mash through the title into the intro: the player name gets a preset value
        for _ in range(120):
            pb.press("a")
            pb.tick(2, render=False)
            pb.release("a")
            pb.tick(6, render=False)
        s = read_snapshot(pb.memory, 1260)
        assert s.player_name != ""
    finally:
        pb.stop(save=False)


def test_strategic_replay_is_repeatable_from_power_on():
    from pokesim.benchmark import run
    from pokesim.config import KNOWN_ROM_SHA1
    if hashlib.sha1(ROM.read_bytes()).hexdigest() not in KNOWN_ROM_SHA1:
        pytest.skip("strategic opening scenario requires a recognized Red or Blue ROM")
    # Allow time to enter full trainer names and the starter's nickname.
    first = run(ROM, "strategic", 1, 12000)
    second = run(ROM, "strategic", 1, 12000)
    assert first == second
    assert "starter" in first["milestones"]
    assert first["frames"] == 12000
    from pokesim.policies.naming import POKEMON_NAMES, TRAINER_NAMES
    game = first["final"]
    assert game["player_name"] in TRAINER_NAMES
    assert game["rival_name"] in TRAINER_NAMES
    assert game["player_name"] != game["rival_name"]
    assert game["party"][0]["nick"] in POKEMON_NAMES


class _ChatLands:
    """The policy's generator, except that the chat's roll to talk lands. The roll still draws, so the stream after
    it is the seeded run's."""

    def __init__(self, rng):
        self.rng, self.rolled = rng, False

    def random(self):
        draw = self.rng.random()
        if self.rolled:
            return draw
        self.rolled = True
        return 0.0

    def __getattr__(self, name):
        return getattr(self.rng, name)


@pytest.mark.parametrize('beside_ball', [False, True], ids=['as-seeded', 'chat-beside-every-ball'])
@pytest.mark.parametrize('starter,dex', [('bulbasaur', 1), ('charmander', 4), ('squirtle', 7)])
def test_all_starters_complete_the_opening_with_the_requested_partner(monkeypatch, starter, dex, beside_ball):
    """The seeded run, and the run where the chat rolls to talk and skips its rest at every step beside a ball, both
    end with the requested starter, so the pick never rests on where a 15% roll happens to fall."""
    from pokesim import config
    from pokesim.benchmark import run
    from pokesim.policies import errands
    from pokesim.strategy_data import SPECIES, WORLD
    if hashlib.sha1(ROM.read_bytes()).hexdigest() not in config.KNOWN_ROM_SHA1:
        pytest.skip('Opening scenario requires a recognized Red or Blue ROM')
    monkeypatch.setattr(config, 'STARTER', starter)
    landed = []
    if beside_ball:
        chat = errands.Detour.chat

        def landing(self, policy, snapshot, mem):
            if not any(o[2] == 'SPRITE_POKE_BALL' and abs(o[0] - snapshot.x) + abs(o[1] - snapshot.y) == 1
                       for o in WORLD.get(snapshot.map, {}).get('objects', ())):
                return chat(self, policy, snapshot, mem)
            landed.append(snapshot.frame)
            self.next_conversation = 0
            rng = policy.rng
            policy.rng = _ChatLands(rng)
            try:
                return chat(self, policy, snapshot, mem)
            finally:
                policy.rng = rng

        monkeypatch.setattr(errands.Detour, 'chat', landing)
    result = run(ROM, 'strategic', 1, 96000, target='pokedex')
    assert bool(landed) == beside_ball
    assert result['success'], result['final_screen']
    assert SPECIES[result['final']['party'][0]['species']]['dex'] == dex
    assert result['recovery_reloads'] == 0
