"""The heal goal holds through dialogue on the way to a Pokémon Center.

Gold, badges_8 rung: on Victory Road the heal spans alternated with 44-frame league_will spans, because
each conversation step set the journey goal and returned before the heal could replace it. The nurse
talk ran under league_will, so the restore never landed in a heal span (#261).
"""
from tests.test_gen2_battle_start import Cartridge, policy_on_route

from pokesim.gen2.policy import Goal
from pokesim.runtime.policy import PolicyContext

HEAL = Goal('heal', 'Restore the team at a Pokémon Center', 'VIOLET_POKECENTER_1F', 3, 3, 'up')


def test_a_conversation_on_the_heal_trip_keeps_the_heal_goal(data, monkeypatch):
    policy, snapshot, hunt, _ = policy_on_route(data, monkeypatch)
    policy.heal.offer = lambda policy, snapshot: (HEAL, None)
    snapshot.script_running = 255
    policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wScriptRunning=255, wMapWidth=20)))
    assert policy.mode == 'conversation' and policy.goal is HEAL


def test_a_conversation_with_nothing_to_heal_keeps_the_journey_goal(data, monkeypatch):
    policy, snapshot, hunt, _ = policy_on_route(data, monkeypatch)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    snapshot.script_running = 255
    policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wScriptRunning=255, wMapWidth=20)))
    assert policy.mode == 'conversation' and policy.goal.key == 'collection_wait'


def test_healing_stands_down_behind_the_shutters_and_not_in_the_street_lobbies(data, monkeypatch):
    # The way from the underground passage to the nurse goes through a lobby on the shutters' map. Healing
    # stood down there, so the walk turned back, and the heal and the story took turns for good.
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    snapshot.map = data.map_ids['GOLDENROD_UNDERGROUND_SWITCH_ROOM_ENTRANCES']
    for (x, y), blocked in {(21, 28): False, (5, 28): False, (23, 4): True, (2, 2): True, (20, 12): True}.items():
        snapshot.x, snapshot.y = x, y
        assert policy.heal_blocked(snapshot) is blocked, (x, y)


def test_a_starting_battle_keeps_its_goal_through_the_script(data, monkeypatch):
    policy, snapshot, hunt, _ = policy_on_route(data, monkeypatch)
    policy.goal = hunt
    policy.heal.offer = lambda policy, snapshot: (HEAL, None)
    snapshot.script_running, snapshot.wild_pending = 255, 55
    policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wScriptRunning=255, wTempWildMonSpecies=55,
                                                                wMapWidth=20)))
    assert policy.goal is hunt
