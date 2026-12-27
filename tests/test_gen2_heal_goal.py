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
from pokesim.runtime.policy import Action, PolicyContext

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


class Trips:
    """A policy whose worn party is offered a heal by the real ``Heal.offer``, on the way to ``goal``.

    Only the cartridge's reads around the decision are stood in for: the party's wear, the Center that is
    reachable and the walk to it. The offer, the ballot and the errand's own state are the real ones."""

    def __init__(self, data, monkeypatch, goal, rung='gifts', site='rung'):
        from types import SimpleNamespace

        from pokesim.gen2 import ledger
        from pokesim.planning.ledger import PP
        self.data, self.goal, self.rung, self.site = data, goal, rung, site
        self.policy, self.snapshot, _, _ = policy_on_route(data, monkeypatch)
        policy, snapshot = self.policy, self.snapshot
        self.worn, self.route = True, [(6, 7)]
        policy.journey = self.journey
        policy.errand_allowed = lambda snapshot, mem: True
        policy.shop.offer = lambda policy, snapshot, **kwargs: (None, None)
        policy.boss_ready = lambda snapshot, blocked: 'ready'
        policy.level_lead = lambda snapshot: None
        policy.heal_blocked = lambda snapshot: False
        nurse = {'x': 3, 'y': 1}
        policy.center = lambda snapshot: (data.map_ids['VIOLET_POKECENTER_1F'], nurse)
        policy.nav.toward = lambda *args, **kwargs: self.route
        policy.walk = lambda *args, **kwargs: Action('left', 8, 16)
        monkeypatch.setattr(ledger, 'walk_spent', lambda data, party: self.worn)
        monkeypatch.setattr(ledger, 'cured', lambda data, snapshot: snapshot)
        monkeypatch.setattr('pokesim.gen2.training.training_spent', lambda policy, party: None)
        monkeypatch.setattr(ledger, 'battle_room', lambda data, snapshot: {PP: 1})
        monkeypatch.setattr('pokesim.gen2.flight.shortcut', lambda *args: None)
        snapshot.event, snapshot.flash, snapshot.badges = lambda name: False, True, 0
        snapshot.pockets = {'items': (), 'balls': ((data.items['POKE_BALL'], 5),)}
        snapshot.party = (SimpleNamespace(egg=False, moves=(), pp=(), hp=1, max_hp=20, status=0, level=5, species=155,
                                          held_item=0, name='A'),)

    def journey(self, snapshot, mem):
        policy = self.policy
        policy.ladder_hold = None
        policy.ladder_rung, policy.collection_goal = self.rung, self.goal
        policy.collection_decision = policy.decisions if self.site == 'rung' else None
        return self.goal

    def step(self, talking=False):
        self.policy.menu = None
        self.snapshot.frame += 60
        self.snapshot.script_running = 255 if talking else 0
        self.policy.step(PolicyContext(self.snapshot, self.policy.clock,
                                       Cartridge(self.data, wScriptRunning=self.snapshot.script_running, wMapWidth=20)))

    def trip(self, talking=False):
        """One heal trip: the party is worn, walks two steps toward the nurse and is healthy again."""
        self.worn = True
        if talking:
            self.step(talking=True)
        self.step()
        assert self.policy.goal.key == 'heal'
        self.step()
        self.worn = False
        self.step()
        assert self.policy.goal is self.goal

    def aside(self, key):
        from pokesim.gen2.standdown import standing_down
        return standing_down(self.policy, key)


GIFT = Goal('collection_gift', 'Receive a gift', 'MOUNT_MORTAR_B1F', 16, 4)


def test_heal_trips_that_keep_turning_a_goal_back_set_it_aside(data, monkeypatch):
    """Crystal turned back from one gift about 590 times. Its battles gave levels, so no stuck clock ran out."""
    from pokesim.gen2.standdown import HEAL_LIMIT, rung_key
    trips = Trips(data, monkeypatch, GIFT)
    for _ in range(HEAL_LIMIT - 1):
        trips.trip()
    assert not trips.aside(rung_key('gifts'))
    trips.worn = True
    trips.step()
    # The heal that is under way still runs.
    assert trips.aside(rung_key('gifts')) and trips.policy.goal.key == 'heal'


def test_a_heal_trip_that_starts_in_a_conversation_counts(data, monkeypatch):
    from pokesim.gen2.standdown import HEAL_LIMIT, rung_key
    trips = Trips(data, monkeypatch, GIFT)
    for _ in range(HEAL_LIMIT):
        assert not trips.aside(rung_key('gifts'))
        trips.trip(talking=True)
    assert trips.aside(rung_key('gifts'))


def test_two_hunts_do_not_share_their_heal_trips(data, monkeypatch):
    from pokesim.gen2.standdown import HEAL_LIMIT, hunt_key
    trips = Trips(data, monkeypatch, Goal('collection_hunt', 'Hunt', 'ROUTE_30', 5, 5), rung='hunt')

    def hunting(species, count):
        for _ in range(count):
            trips.policy.collection['target'] = {'species': species, 'time': 'any', 'map': data.map_ids['ROUTE_30'],
                                                 'method': 'grass', 'chance': 30}
            trips.trip()
    hunting(16, HEAL_LIMIT - 1)
    hunting(19, HEAL_LIMIT - 1)
    assert not trips.aside(hunt_key(16)) and not trips.aside(hunt_key(19))
    hunting(19, 1)
    assert trips.aside(hunt_key(19)) and not trips.aside(hunt_key(16))
    assert trips.policy.collection['target'] is None


def test_a_heal_with_no_route_counts_no_trip(data, monkeypatch):
    from pokesim.gen2.standdown import HEAL_LIMIT, rung_key
    trips = Trips(data, monkeypatch, GIFT)
    trips.policy.no_route_waiting = lambda goal: goal.key == 'heal'
    for _ in range(3 * HEAL_LIMIT):
        trips.worn = True
        trips.step()
        assert trips.policy.goal is GIFT
        trips.worn = False
        trips.step()
    assert not trips.aside(rung_key('gifts'))


def test_heal_trips_on_the_way_to_the_contest_set_the_contest_aside(data, monkeypatch):
    from pokesim.gen2.contest import CONTEST_KEY
    from pokesim.gen2.standdown import HEAL_LIMIT
    enter = Goal('contest_enter', 'Enter the Bug-Catching Contest', 'ROUTE_35_NATIONAL_PARK_GATE', 2, 2, 'up')
    trips = Trips(data, monkeypatch, enter, site='story')
    trips.policy.collection['contest'] = {'entered': False, 'started': 0}
    for _ in range(HEAL_LIMIT - 1):
        trips.trip()
    assert trips.policy.collection['contest'] and not trips.aside(CONTEST_KEY)
    trips.trip()
    assert 'contest' not in trips.policy.collection and trips.aside(CONTEST_KEY)


def test_a_goal_whose_map_is_reached_counts_its_heal_trips_afresh(data, monkeypatch):
    from pokesim.gen2.standdown import HEAL_LIMIT, rung_key
    trips = Trips(data, monkeypatch, GIFT)
    for _ in range(HEAL_LIMIT - 1):
        trips.trip()
    here, trips.snapshot.map = trips.snapshot.map, data.map_ids[GIFT.map_name]
    trips.step()
    trips.snapshot.map = here
    for _ in range(HEAL_LIMIT - 1):
        trips.trip()
    assert not trips.aside(rung_key('gifts'))


def test_heal_trips_on_a_story_walk_set_nothing_aside(data, monkeypatch):
    from pokesim.gen2.standdown import HEAL_LIMIT
    from pokesim.planning.monitor import STOOD_DOWN
    trips = Trips(data, monkeypatch, Goal('league_will', 'Beat Will', 'WILLS_ROOM', 5, 5), site='story')
    for _ in range(3 * HEAL_LIMIT):
        trips.trip()
    assert not trips.policy.monitor_tables.get(STOOD_DOWN)


def test_a_heal_trip_a_save_interrupts_counts_once(data, monkeypatch):
    from pokesim.gen2.errands import Heal
    from pokesim.gen2.standdown import HEAL_LIMIT, rung_key
    trips = Trips(data, monkeypatch, GIFT)
    trips.step()
    for _ in range(HEAL_LIMIT):
        saved, trips.policy.heal = trips.policy.heal.state_dict(), Heal()
        trips.policy.heal.load_state_dict(saved)
        trips.step()
    assert trips.policy.goal.key == 'heal' and not trips.aside(rung_key('gifts'))
    # A save from before the count was kept.
    old = Heal()
    old.load_state_dict({'map': 3})
    assert old.map == 3 and old.counted is False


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
