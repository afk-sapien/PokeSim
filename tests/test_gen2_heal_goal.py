"""The heal goal holds through dialogue on the way to a Pokémon Center.

Gold, badges_8 rung: on Victory Road the heal spans alternated with 44-frame league_will spans, because
each conversation step set the journey goal and returned before the heal could replace it. The nurse
talk ran under league_will, so the restore never landed in a heal span (#261).
"""
from collections import deque

import pytest
from tests.test_gen2_battle_start import Cartridge, policy_on_route

from pokesim.gen2.policy import Goal
from pokesim.gen2.routes import Regions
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


def heal_trips(policy, snapshot, data, monkeypatch, count, *, site='rung', arrive=False):
    """``count`` decisions that each start a heal trip on the way to a gift two maps away."""
    gift = Goal('collection_gift', 'Receive a gift', 'MOUNT_MORTAR_B1F', 16, 4)

    def journey(snapshot, mem):
        policy.ladder_hold = None
        policy.ladder_rung, policy.ladder_pick = 'gifts', 'gifts:collection_gift'
        policy.collection_goal = gift
        policy.collection_decision = policy.decisions if site == 'rung' else None
        return gift

    def offer(policy, snapshot):
        if arrive:
            return None, None
        policy.heal.map = data.map_ids['VIOLET_POKECENTER_1F']
        return HEAL, None
    policy.journey, policy.heal.offer = journey, offer
    policy.shop.offer = lambda policy, snapshot: (None, None)
    policy.errand_allowed = lambda snapshot, mem: True
    monkeypatch.setattr('pokesim.gen2.flight.shortcut', lambda *args: 'fly')
    snapshot.event, snapshot.flash = lambda name: False, True
    snapshot.pockets = {'items': (), 'balls': ((data.items['POKE_BALL'], 5),)}
    here = snapshot.map
    if arrive:
        snapshot.map = data.map_ids[gift.map_name]
    for _ in range(count):
        # The nurse ends the trip, and the next decision sets out again.
        policy.heal.map = policy.menu = None
        snapshot.frame += 60
        policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wMapWidth=20)))
    snapshot.map = here


def test_heal_trips_that_keep_turning_a_goal_back_set_it_aside(data, monkeypatch):
    """Crystal turned back from one gift about 590 times. Its battles gave levels, so no stuck clock ran out."""
    from pokesim.gen2.collection import HEAL_LIMIT
    from pokesim.gen2.standdown import rung_key, standing_down
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    heal_trips(policy, snapshot, data, monkeypatch, HEAL_LIMIT - 1)
    assert policy.goal is HEAL and not standing_down(policy, rung_key('gifts'))
    heal_trips(policy, snapshot, data, monkeypatch, 1)
    assert standing_down(policy, rung_key('gifts'))
    # The heal that is under way still runs.
    assert policy.goal is HEAL


def test_a_goal_that_is_reached_counts_its_heal_trips_afresh(data, monkeypatch):
    from pokesim.gen2.collection import HEAL_LIMIT
    from pokesim.gen2.standdown import rung_key, standing_down
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    heal_trips(policy, snapshot, data, monkeypatch, HEAL_LIMIT - 1)
    heal_trips(policy, snapshot, data, monkeypatch, 1, arrive=True)
    heal_trips(policy, snapshot, data, monkeypatch, HEAL_LIMIT - 1)
    assert not standing_down(policy, rung_key('gifts'))


def test_heal_trips_on_a_story_walk_set_nothing_aside(data, monkeypatch):
    from pokesim.gen2.collection import HEAL_LIMIT
    from pokesim.planning.monitor import STOOD_DOWN
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    heal_trips(policy, snapshot, data, monkeypatch, 3 * HEAL_LIMIT, site='story')
    assert not policy.monitor_tables.get(STOOD_DOWN)


def test_healing_stands_down_behind_the_shutters_and_not_in_the_street_lobbies(data, monkeypatch):
    # The way from the underground passage to the nurse goes through a lobby on the shutters' map. Healing
    # stood down there, so the walk turned back, and the heal and the story took turns for good.
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    snapshot.map = data.map_ids['GOLDENROD_UNDERGROUND_SWITCH_ROOM_ENTRANCES']
    for (x, y), blocked in {(21, 28): False, (5, 28): False, (23, 4): True, (2, 2): True, (20, 12): True,
                              (20, 13): True, (20, 14): False}.items():
        snapshot.x, snapshot.y = x, y
        assert policy.heal_blocked(snapshot) is blocked, (x, y)


@pytest.mark.parametrize('cut, surf', [(False, False), (True, False), (True, True)])
def test_no_place_where_healing_stands_down_turns_a_hurt_run_round_for_good(data, monkeypatch, cut, surf):
    """Outside such a place a hurt run steps toward the nurse, inside one toward its goal. For every start and
    every goal, the walk has to end at one of the two and never come back to where it was."""
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    # The transmitter room stands down between these two events, Burned Tower before the beasts run.
    snapshot.event = lambda name: name == 'EVENT_BEAT_ROCKET_EXECUTIVEF_2'
    regions = Regions(data)
    names = {mid: entry['constant'] for mid, entry in data.maps.items()}
    out = {(mid, r): None for mid, entry in data.maps.items() for w in entry['warps']
           for r in regions.memberships(mid, (w['x'], w['y']), cut, surf, arrive=True)}
    for node in out:
        out[node] = {target for target, _, _ in regions.edges(node, cut, surf)}
    back, shut = {}, set()
    for node, targets in out.items():
        for target in targets & out.keys():
            back.setdefault(target, []).append(node)
        for (x, y), label in regions.regions(node[0], cut, surf).items():
            if label == node[1]:
                snapshot.map, snapshot.x, snapshot.y = node[0], x, y
                if policy.heal_blocked(snapshot):
                    shut.add(node)
                    break

    def toward(*ends):
        """The next region on the shortest way to one of ``ends``, for each region that has one."""
        following, queue = dict.fromkeys(ends), deque(ends)
        while queue:
            node = queue.popleft()
            for source in back.get(node, ()):
                if source not in following:
                    following[source] = node
                    queue.append(source)
        return following

    nurse = toward(*(node for node in out if names[node[0]].endswith('POKECENTER_1F')))
    turned = set()
    for goal in out:
        way = toward(goal)
        for start in out.keys() - shut:
            node, seen = start, set()
            while node is not None and node != goal and node not in seen:
                seen.add(node)
                node = (way if node in shut else nurse).get(node)
            if node in seen:
                turned.add((names[start[0]], goal))
    # Only the far side of the Rocket hideout does, for goals on that same side: the lower floor and the two
    # parts of the floor above that only it leads to. The story has left it by then for the transmitter.
    lower, upper = data.map_ids['TEAM_ROCKET_BASE_B3F'], data.map_ids['TEAM_ROCKET_BASE_B2F']
    far_side = {node for node in out if node[0] == lower}
    far_side |= {(upper, r) for tile in ((3, 2), (3, 6)) for r in regions.memberships(upper, tile, cut, surf, arrive=True)}
    assert {start for start, _ in turned} == {'TEAM_ROCKET_BASE_B3F'}
    assert {goal for _, goal in turned} <= far_side
    # The transmitter's door is not on it.
    door = {(upper, r) for r in regions.memberships(upper, (14, 13), cut, surf)}
    assert door and not door & far_side


def test_a_heal_is_never_aimed_at_a_place_with_no_route_while_another_is_reachable(data, monkeypatch):
    """From every room of every map with a nurse, the heal's Center has a walk when any Center has one."""
    from types import SimpleNamespace

    from pokesim.gen2 import ledger
    monkeypatch.setattr(ledger, 'walk_spent', lambda data, party: True)
    nurses = {mid: next(o for o in entry['objects'] if o['sprite'] == 'SPRITE_NURSE')
              for mid, entry in data.maps.items() if any(o['sprite'] == 'SPRITE_NURSE' for o in entry['objects'])}
    policy, snapshot, _, _ = policy_on_route(data, monkeypatch)
    policy.completed['ice_path'] = 0
    snapshot.badges, snapshot.event = 0, lambda name: True
    snapshot.party = (SimpleNamespace(egg=False, moves=(), pp=(), hp=1, max_hp=20, status=0, level=5, species=155),)
    regions, rooms = policy.nav.regions, 0
    for place in nurses:
        for label in set(regions.regions(place, False, False).values()):
            snapshot.map = place
            snapshot.x, snapshot.y = next(at for at, region in regions.regions(place, False, False).items()
                                          if region == label)
            policy.heal.map = None
            goal, _ = policy.heal.offer(policy, snapshot)
            if goal is None:
                continue
            rooms += 1

            def walk(mid):
                nurse = nurses[mid]
                return regions.route(snapshot, mid, [(nurse['x'], nurse['y'] + 2)])
            if any(walk(mid) is not None for mid in nurses):
                assert walk(data.map_ids[goal.map_name]) is not None, (data.maps[place]['constant'], snapshot.x, snapshot.y)
    assert rooms >= len(nurses)


def test_a_starting_battle_keeps_its_goal_through_the_script(data, monkeypatch):
    policy, snapshot, hunt, _ = policy_on_route(data, monkeypatch)
    policy.goal = hunt
    policy.heal.offer = lambda policy, snapshot: (HEAL, None)
    snapshot.script_running, snapshot.wild_pending = 255, 55
    policy.step(PolicyContext(snapshot, policy.clock, Cartridge(data, wScriptRunning=255, wTempWildMonSpecies=55,
                                                                wMapWidth=20)))
    assert policy.goal is hunt
