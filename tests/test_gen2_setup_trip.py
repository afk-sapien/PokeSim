"""A setup step belongs to the trip it prepares.

Two walking returns of owned legendaries can each want their own sleeper in front. Each return's lead
step stood on the player's tile, so it was priced with no walk and beat the other return's trip, and the
party order flipped every decision with no trip started. A setup is now offered under its trip's key and
priced as that trip, so no setup can outrank the trip it prepares.
"""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, quests
from pokesim.gen2.collection import LEGEND_FRAMES, Rungs, return_price
from tests.game_data import gen2_game


@pytest.fixture(scope='module', params=['gold', 'crystal'])
def real_data(request):
    return gen2_game(request.param)


ROOMS = {243: 'ROUTE_36', 244: 'ROUTE_37', 245: 'TIN_TOWER_1F', 249: 'WHIRL_ISLAND_LUGIA_CHAMBER', 250: 'TIN_TOWER_ROOF'}
FOUGHT = {245: 'EVENT_FOUGHT_SUICUNE', 249: 'EVENT_FOUGHT_LUGIA', 250: 'EVENT_FOUGHT_HO_OH'}
# Each return's own sleeper, by species.
SLEEPERS = {243: 96, 244: 102, 245: 103, 249: 40, 250: 94}
# Raikou and Entei roam in both games, and each wants its own lead here.
ROAMING = {243, 244}
SETUPS = {'collection_static_lead', 'collection_roam_lead'}
LEGENDS = {245: 'legend_suicune', 249: 'legend_lugia', 250: 'legend_ho_oh'}


def mon(data, species, trainer):
    return SimpleNamespace(species=species, dex=species, level=50, moves=(1, 0, 0, 0), pp=(10, 0, 0, 0), egg=False,
                           box=None, stats=(200, 100, 100, 100, 100, 100), trainer_id=trainer,
                           dvs=(trainer % 16, 0, 0, 0, 0), name=data.species[species]['name'], held_item=0, hp=200)


class Returns:
    """Walking returns of owned legendaries, each with its own best sleeper in the party.

    ``maps`` gives the walk to each legendary's room in maps, or to the route a roaming beast is searched
    on. ``front`` is the legendary whose sleeper leads the party at the start, or None for a leader that
    sleeps nothing. Each decision offers the returns as the collection does, and the pick runs: a lead step
    swaps its sleeper to the front, and a trip ends the run.
    """

    def __init__(self, data, monkeypatch, maps, front=None, roaming=ROAMING):
        from pokesim.gen2.policy import Goal, Policy
        self.Goal, self.maps = Goal, dict(maps)
        policy = self.policy = Policy(data)
        rooms = {data.map_ids[ROOMS[dex]]: dex for dex in maps}
        policy.nav = SimpleNamespace(walk=lambda snapshot, target: [None] * self.maps[rooms[target]] if target in rooms else [])
        policy.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 9, 9, 'up')
        policy.storage_goal = lambda snapshot: Goal('collection_box', 'Use the PC', 'CHERRYGROVE_POKECENTER_1F', 1, 1)
        policy.returned = set(maps)
        # A plan demands another copy of each, so every return is worth one new entry.
        policy.demand = {dex: 1 for dex in maps}
        self.sleepers = {dex: mon(data, SLEEPERS[dex], 10 + dex) for dex in maps}
        best = {(sleeper.species, dex) for dex, sleeper in self.sleepers.items()}
        sleepers = {sleeper.species for sleeper in self.sleepers.values()}
        monkeypatch.setattr(quests, 'sleep_chance', lambda policy, mon, species, level:
                            0.9 if (mon.species, species) in best else 0.5 if mon.species in sleepers else 0.0)
        # A roaming beast's lead is its own sleeper, fast enough already, and its search is its route.
        monkeypatch.setattr(quests, 'roam_lead', lambda policy, snapshot, wanted: (self.sleepers[wanted[0]['species']], 1))
        monkeypatch.setattr(quests, 'roam_search', lambda policy, snapshot, wanted, Goal:
                            Goal('collection_roam_shift', 'Search', ROOMS[wanted[0]['species']], 1, 1))
        roamers = tuple({'species': dex, 'map': data.map_ids[ROOMS[dex]], 'level': 40} for dex in sorted(maps) if dex in roaming)
        party = [mon(data, 160, 1)] + [self.sleepers[dex] for dex in sorted(maps)]
        if front is not None:
            party.remove(self.sleepers[front])
            party.insert(0, self.sleepers[front])
        events = {'EVENT_RELEASED_THE_BEASTS', 'EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_KOJI_ALLOWS_YOU_PASSAGE_TO_TIN_TOWER',
                  'EVENT_BEAT_SAGE_GAKU', 'EVENT_BEAT_SAGE_MASA', 'EVENT_BEAT_SAGE_KOJI'}
        events |= {flag for dex, flag in FOUGHT.items() if dex not in maps}
        items = ((data.items['RAINBOW_WING'], 1), (data.items['SILVER_WING'], 1))
        self.snapshot = SimpleNamespace(party=party, stored=[], map=data.map_ids['CHERRYGROVE_CITY'], x=5, y=5,
                                        active_box=0, owned={243, 244, 245, 249, 250, 251}, roamers=roamers, can_catch=True,
                                        money=100000, pockets={'balls': [(data.items['ULTRA_BALL'], 20)]}, items=items,
                                        event=lambda name: name in events, badges=0xffff)

    def decide(self):
        policy, snapshot = self.policy, self.snapshot
        rungs = Rungs(policy, snapshot)
        for dex in sorted(policy.returned):
            rungs.offer('returned', *return_price(policy, snapshot, dex), LEGEND_FRAMES,
                        lambda dex=dex: quests.legends(policy, snapshot, self.Goal, returned={dex}))
        pick = rungs.decision().pick
        pick.commit()
        collection.count_setup(policy, pick)
        policy.ladder_record = pick.source
        policy.decisions += 1
        return pick

    def run(self, decisions=8):
        """The map of the trip that starts within ``decisions`` decisions, or None, and the party reorders
        before it."""
        orders = 0
        for _ in range(decisions):
            pick = self.decide()
            menu, self.policy.menu = self.policy.menu, None
            if pick.goal.key not in SETUPS:
                return pick.goal.map_name, orders
            party = self.snapshot.party
            party[0], party[menu.slot] = party[menu.slot], party[0]
            orders += 1
        return None, orders


@pytest.mark.parametrize('front', [None, 249, 250])
@pytest.mark.parametrize('near', [249, 250])
def test_two_returns_with_their_own_sleepers_start_the_nearer_trip(real_data, monkeypatch, near, front):
    """The Silver loop: two returns, each with its own best sleeper. The nearer trip starts and the party
    order changes at most once, whichever sleeper leads at the start. ``near`` swapped is the mirror case."""
    far = ({249, 250} - {near}).pop()
    returns = Returns(real_data, monkeypatch, {near: 3, far: 5}, front)
    assert returns.run() == (ROOMS[near], 0 if front == near else 1)


@pytest.mark.parametrize('front', [None, 243, 244])
@pytest.mark.parametrize('near', [243, 244])
def test_two_roaming_returns_with_their_own_leads_start_the_nearer_search(real_data, monkeypatch, near, front):
    """The roaming class: each beast's lead step stood on the player's tile like a static one's."""
    far = ({243, 244} - {near}).pop()
    returns = Returns(real_data, monkeypatch, {near: 3, far: 5}, front)
    assert returns.run() == (ROOMS[near], 0 if front == near else 1)


@pytest.mark.parametrize('front', [None, 243, 249])
@pytest.mark.parametrize('near', [243, 249])
def test_a_roaming_and_a_static_return_start_the_nearer_trip(real_data, monkeypatch, near, front):
    """Across the two classes: a roaming beast's lead and a static legendary's sleeper."""
    far = ({243, 249} - {near}).pop()
    returns = Returns(real_data, monkeypatch, {near: 3, far: 5}, front)
    assert returns.run() == (ROOMS[near], 0 if front == near else 1)


@pytest.mark.parametrize('real_data', ['crystal'], indirect=True)
@pytest.mark.parametrize('front', [None, 245, 249, 250])
@pytest.mark.parametrize('near', [245, 249, 250])
def test_three_returns_with_their_own_sleepers_start_the_nearest_trip(real_data, monkeypatch, near, front):
    """Only Crystal keeps three static legendaries."""
    maps = {dex: 3 if dex == near else 5 + dex % 3 for dex in (245, 249, 250)}
    returns = Returns(real_data, monkeypatch, maps, front)
    assert returns.run() == (ROOMS[near], 0 if front == near else 1)


@pytest.mark.parametrize('front', [None, 250])
@pytest.mark.parametrize('near', [243, 249, 250])
def test_five_returns_at_once_start_ho_ohs_trip_without_a_setup_stand_down(real_data, monkeypatch, near, front):
    """Silver, Dec 13: all five legendaries came back at once, each with its own sleeper, and Ho-Oh's trip
    stood down at SETUP_LIMIT, so it was never made. Every trip starts in turn, nearest first, the party
    order changes at most once per trip started, and no trip's setups stand down. Gold and Silver's Suicune
    roams, Crystal's waits in the Tin Tower."""
    from pokesim.gen2.standdown import setup_key, standing_down
    roaming = ROAMING if real_data.game == 'crystal' else ROAMING | {245}
    maps = {dex: 3 if dex == near else 5 + dex % 5 for dex in (243, 244, 245, 249, 250)}
    returns = Returns(real_data, monkeypatch, maps, front, roaming)
    policy = returns.policy
    rooms = {room: dex for dex, room in ROOMS.items()}
    trips, orders, keys = [], 0, set()
    for _ in range(40):
        if not policy.returned:
            break
        pick = returns.decide()
        keys.add(pick.candidate.key)
        menu, policy.menu = policy.menu, None
        if pick.goal.key in SETUPS:
            party = returns.snapshot.party
            party[0], party[menu.slot] = party[menu.slot], party[0]
            orders += 1
            continue
        # The trip starts, and its legendary is met and declined: it is no longer a return.
        dex = rooms[pick.goal.map_name]
        trips.append(dex)
        policy.returned.discard(dex)
        del returns.maps[dex]
    assert trips[0] == near and sorted(trips) == [243, 244, 245, 249, 250]
    assert orders <= len(trips)
    assert not any(standing_down(policy, setup_key(key)) for key in keys)


def test_roamers_met_between_ho_ohs_lead_steps_do_not_stand_its_trip_down(real_data, monkeypatch):
    """Silver, Dec 13, the live order: five returns came back at once. Ho-Oh's lead step put its sleeper in
    front, then a roaming beast came onto a near route, and its roam lead put its own sleeper in front
    instead. That happened for Suicune, Entei and Raikou in turn, each trip made and each beast met and
    refused, so Ho-Oh's lead started four times with its trip never made, and its setups stood down 7 s
    after Raikou was refused. Every pick in between was a trip made, so it was no loop: Ho-Oh's trip starts
    once the last roamer is gone, and no setup stands down."""
    from pokesim.gen2.standdown import setup_key, standing_down
    if real_data.game == 'crystal':
        pytest.skip("Crystal's Suicune waits in the Tin Tower, so only two beasts roam")
    maps = {243: 12, 244: 12, 245: 12, 249: 8, 250: 3}
    returns = Returns(real_data, monkeypatch, maps, None, ROAMING | {245})
    policy, party = returns.policy, returns.snapshot.party
    rooms = {room: dex for dex, room in ROOMS.items()}
    hooh = returns.sleepers[250]

    def step():
        pick = returns.decide()
        menu, policy.menu = policy.menu, None
        if pick.goal.key in SETUPS:
            party[0], party[menu.slot] = party[menu.slot], party[0]
        return pick

    for roamer in (245, 244, 243):
        pick = step()
        assert pick.goal.key == 'collection_static_lead' and party[0] is hooh
        # The beast comes onto the next route, so its search is nearer than Ho-Oh's tower: its lead, then its
        # trip, and the beast is met and refused.
        returns.maps[roamer] = 0
        assert step().goal.key == 'collection_roam_lead' and party[0] is returns.sleepers[roamer]
        pick = step()
        assert rooms[pick.goal.map_name] == roamer
        policy.returned.discard(roamer)
        del returns.maps[roamer]
    picks = [step() for _ in range(2)]
    assert [pick.goal.key for pick in picks] == ['collection_static_lead', 'legend_ho_oh']
    assert not standing_down(policy, setup_key('returned:legend_ho_oh'))


def test_two_leads_flipping_with_no_trip_started_still_stand_down(real_data, monkeypatch):
    """The other edge of the setup count, setup steps repeated with no trip made in between: Lugia's and
    Ho-Oh's lead steps take turns, each undoing the other, and neither trip starts. Each trip's setups reach
    SETUP_LIMIT and stand down, so the loop guard keeps its job."""
    from pokesim.gen2.collection import SETUP_LIMIT
    from pokesim.gen2.standdown import setup_key, standing_down
    returns = Returns(real_data, monkeypatch, {249: 3, 250: 5})
    policy, party = returns.policy, returns.snapshot.party
    for turn in range(2 * SETUP_LIMIT):
        # Each lead step leaves the other trip the nearer one, so the next decision undoes it.
        near, far = (249, 250) if turn % 2 == 0 else (250, 249)
        returns.maps.update({near: 3, far: 5})
        pick = returns.decide()
        menu, policy.menu = policy.menu, None
        assert pick.goal.key == 'collection_static_lead' and pick.candidate.key == f'returned:{LEGENDS[near]}'
        party[0], party[menu.slot] = party[menu.slot], party[0]
        assert party[0] is returns.sleepers[near]
    assert standing_down(policy, setup_key('returned:legend_lugia'))
    assert standing_down(policy, setup_key('returned:legend_ho_oh'))


def test_a_lead_taking_turns_with_a_release_visit_still_stands_down(real_data, monkeypatch):
    """A trip is a goal that a counted setup prepared, so only its start clears the setup counts. A release
    visit is not one: no setup prepared it. Lugia's lead step takes turns with a release visit that puts the
    old leader back in front (#234, before the visit kept the lead), and Lugia's trip never starts. Each lead
    is a new start, the visit clears nothing, and the lead's setups stand down at SETUP_LIMIT."""
    from pokesim.gen2.collection import ERRAND_FRAMES, SETUP_LIMIT
    from pokesim.gen2.standdown import setup_key, standing_down
    from pokesim.planning.arbiter import Tier
    returns = Returns(real_data, monkeypatch, {249: 3})
    policy, snapshot, party = returns.policy, returns.snapshot, returns.snapshot.party
    key, leader = setup_key('returned:legend_lugia'), party[0]
    for turn in range(1, SETUP_LIMIT + 1):
        pick = returns.decide()
        menu, policy.menu = policy.menu, None
        assert pick.goal.key == 'collection_static_lead' and pick.candidate.key == 'returned:legend_lugia'
        party[0], party[menu.slot] = party[menu.slot], party[0]
        assert started(policy, 'returned:legend_lugia') == turn % SETUP_LIMIT
        assert standing_down(policy, key) == (turn == SETUP_LIMIT)
        rungs = Rungs(policy, snapshot)
        rungs.offer('release', Tier.UPKEEP, 1.0, ERRAND_FRAMES,
                    lambda: returns.Goal('collection_release', 'Make room in storage', 'CHERRYGROVE_POKECENTER_1F', 1, 1))
        visit = rungs.decision().pick
        visit.commit()
        collection.count_setup(policy, visit)
        policy.decisions += 1
        assert visit.goal.trip is None
        # The visit counts nothing, clears nothing and puts the old leader back in front.
        assert started(policy, 'returned:legend_lugia') == turn % SETUP_LIMIT
        slot = party.index(leader)
        party[0], party[slot] = leader, party[0]


def test_a_setup_is_priced_as_its_trip_and_offered_under_its_key(real_data, monkeypatch):
    """The lead step stands where the player stands, but it is the first step of its trip: the same key, and
    the walk to the setup and on to the trip."""
    returns = Returns(real_data, monkeypatch, {249: 3, 250: 5})
    policy, snapshot = returns.policy, returns.snapshot
    rungs = Rungs(policy, snapshot)
    rungs.offer('returned', *return_price(policy, snapshot, 249), LEGEND_FRAMES,
                lambda: quests.legends(policy, snapshot, returns.Goal, returned={249}))
    setup, = rungs.candidates
    assert rungs.offers[0].goal.key == 'collection_static_lead'
    assert setup.key == 'returned:legend_lugia'
    assert setup.expected_frames == LEGEND_FRAMES + 3 * collection.MAP_FRAMES


def short_of_ultras(returns, monkeypatch, mart_maps):
    """``returns`` with three Ultra Balls and twenty Great Balls, so Lugia's trip starts with the buy of its
    stock (quests.ball_buy), and the walk to Blackthorn Mart ``mart_maps`` maps long. A step's walk goes on
    from its own map to its trip's (Rungs.travel), from a copy of the snapshot on the step's map."""
    data, policy, snapshot = returns.policy.data, returns.policy, returns.snapshot
    snapshot.pockets['balls'] = [(data.items['GREAT_BALL'], 20), (data.items['ULTRA_BALL'], 3)]
    mart, room = data.map_ids['BLACKTHORN_MART'], data.map_ids[ROOMS[249]]
    policy.nav.walk = lambda snapshot, target: [None] * {mart: mart_maps, room: returns.maps[249]}.get(target, 0)
    monkeypatch.setattr(collection, 'replace', lambda snapshot, **changes: SimpleNamespace(**{**vars(snapshot), **changes}))
    return policy, snapshot


def test_a_trip_short_of_balls_is_priced_from_its_buy_step(real_data, monkeypatch):
    """The ball buy is the trip's first step: offered under the trip's key at the trip's price, with the walk
    to the shop and on from it to the trip."""
    returns = Returns(real_data, monkeypatch, {249: 3})
    policy, snapshot = short_of_ultras(returns, monkeypatch, 2)
    rungs = Rungs(policy, snapshot)
    rungs.offer('returned', *return_price(policy, snapshot, 249), LEGEND_FRAMES,
                lambda: quests.legends(policy, snapshot, returns.Goal, returned={249}))
    buy, = rungs.candidates
    goal = rungs.offers[0].goal
    assert goal.key == 'collection_static_balls' and goal.map_name == 'BLACKTHORN_MART'
    assert goal.trip.key == 'legend_lugia' and buy.key == 'returned:legend_lugia'
    assert buy.expected_frames == LEGEND_FRAMES + (2 + 3) * collection.MAP_FRAMES


def test_a_trip_that_buys_its_balls_and_leads_its_sleeper_starts(real_data, monkeypatch):
    """A healthy trip can take three setup steps: the buy, the withdraw of its sleeper and the lead. None of
    them stands the trip down (collection.SETUP_LIMIT), and the trip starts after the buy and the lead."""
    returns = Returns(real_data, monkeypatch, {249: 3})
    policy, snapshot = short_of_ultras(returns, monkeypatch, 1)
    data = policy.data
    first = returns.decide()
    assert first.goal.key == 'collection_static_balls' and started(policy, 'returned:legend_lugia') == 1
    snapshot.pockets['balls'] = [(data.items['GREAT_BALL'], 20), (data.items['ULTRA_BALL'], 10)]
    assert returns.run() == (ROOMS[249], 1)
    assert collection.SETUP_LIMIT >= 2 * 3


def test_the_shop_errand_buys_a_trips_balls_and_the_buy_step_counts_once(real_data, monkeypatch):
    """The buy step starts the trip, and the shop errand buys. The step's pick names the phase (collection.journey),
    which opens the shop's rows for the meeting (ledger.supplies), and the errand meets that need in the step's
    place (planning/decide.serve), on the way to the shop and at it. The rung picks the step again in each of
    those decisions, so it counts as one setup start (collection.count_setup)."""
    from dataclasses import replace
    from pokesim.gen2.ledger import BALL_STOCK
    from pokesim.gen2.pipeline import Ballot
    from pokesim.planning.decide import NEED
    returns = Returns(real_data, monkeypatch, {249: 3})
    policy, snapshot = short_of_ultras(returns, monkeypatch, 1)
    data, ultra = policy.data, policy.data.items['ULTRA_BALL']
    # Hops as the map route gives them, and Blackthorn Mart the one shop whose clerk can be walked to.
    mart, maps = data.map_ids['BLACKTHORN_MART'], {data.map_ids['BLACKTHORN_MART']: 1, data.map_ids[ROOMS[249]]: 3}
    policy.nav.walk = lambda snapshot, target: [(None, target, None, None)] * maps.get(target, 0)
    policy.nav.regions = SimpleNamespace(route=lambda snapshot, mid, *args, **kwargs: [] if mid == mart else None,
                                         between=lambda *args: False)
    policy.completed['red'] = 1
    snapshot.hall_of_fame_count = 1
    snapshot.event = lambda name, event=snapshot.event: name == 'EVENT_GAVE_MYSTERY_EGG_TO_ELM' or event(name)
    for _ in range(3):
        pick = returns.decide()
        policy.collection['phase'] = pick.source
        ballot = Ballot()
        ballot.extend([replace(pick, commit=None)])
        errand, commit = policy.shop.offer(policy, snapshot)
        assert pick.goal.key == 'collection_static_balls' and errand is not None
        assert ballot.errand(errand, 'shop', commit=commit) is errand and ballot.decision.rule == NEED
        assert started(policy, 'returned:legend_lugia') == 1
        ballot.commit()
        assert errand.map_name == pick.goal.map_name and policy.shop.purchase == (ultra, BALL_STOCK - 3)
        snapshot.map = mart


def started(policy, key):
    """Setup steps counted for the trip offered under ``key`` since it last started (collection.count_setup)."""
    from pokesim.gen2.standdown import monitor, setup_key
    return monitor(policy).spent(setup_key(key))


@pytest.mark.parametrize('near', [249, 250])
def test_a_trip_that_gets_cheaper_after_a_setup_wins_and_no_setup_runs_twice(real_data, monkeypatch, near):
    """After one trip's setup is done, the other trip gets cheaper for another reason. The choice may move to
    it, but each setup runs once. The trip that started was prepared by its own counted setup, so its start
    clears every setup count, the trip left's too (collection.count_setup)."""
    far = ({249, 250} - {near}).pop()
    returns = Returns(real_data, monkeypatch, {near: 3, far: 5})
    first = returns.decide()
    assert first.goal.key == 'collection_static_lead' and first.goal.trip.map_name == ROOMS[near]
    menu, returns.policy.menu = returns.policy.menu, None
    party = returns.snapshot.party
    party[0], party[menu.slot] = party[menu.slot], party[0]
    returns.maps[far] = 2
    assert returns.run() == (ROOMS[far], 1)
    policy = returns.policy
    near_key, far_key = 'returned:' + first.goal.trip.key, f'returned:legend_{"lugia" if far == 249 else "ho_oh"}'
    assert started(policy, near_key) == 0 and started(policy, far_key) == 0


@pytest.mark.parametrize('dex', [249, 250])
def test_a_boxed_sleeper_withdrawn_then_led_does_not_stand_its_trip_down(real_data, monkeypatch, dex):
    """A sleeper waiting in the PC takes two setup steps, the withdraw and then the lead, and both are healthy.
    A Gen II replay did just this, and a limit of 2 stood the trip down at the lead, so it never started."""
    from pokesim.gen2.standdown import setup_key, standing_down
    returns = Returns(real_data, monkeypatch, {dex: 3})
    policy, snapshot = returns.policy, returns.snapshot
    # The PC on the player's map, so the withdraw's walk on to the trip starts where the player stands.
    policy.storage_goal = lambda snapshot: returns.Goal('collection_box', 'Use the PC', 'CHERRYGROVE_CITY', 1, 1)
    sleeper = returns.sleepers[dex]
    snapshot.party.remove(sleeper)
    sleeper.box, sleeper.position = 0, 0
    snapshot.stored, snapshot.box_counts = [sleeper], [1] + [0] * 13
    assert returns.decide().goal.key == 'collection_activity_team'
    snapshot.stored.remove(sleeper)
    sleeper.box = None
    snapshot.party.append(sleeper)
    lead = returns.decide()
    assert lead.goal.key == 'collection_static_lead'
    key = 'returned:' + lead.goal.trip.key
    assert started(policy, key) == 2 and not standing_down(policy, setup_key(key))
    party, menu = snapshot.party, policy.menu
    policy.menu = None
    party[0], party[menu.slot] = party[menu.slot], party[0]
    assert returns.run() == (ROOMS[dex], 0)
    assert started(policy, key) == 0


@pytest.mark.parametrize('counted', [True, False])
@pytest.mark.parametrize('near', [249, 250])
def test_setups_that_flip_the_party_stand_down_and_a_trip_starts(real_data, monkeypatch, near, counted):
    """The backstop: with each setup priced as standing work, as before the trip owned it, two returns' leads
    flip the party forever. At SETUP_LIMIT starts with no trip, a trip's setups stand down and a trip
    starts. Without the count the same returns loop, which shows the count is what ends it."""
    monkeypatch.setattr(Rungs, 'travel', lambda self, goal: self.walk(self.snapshot, goal))
    if not counted:
        monkeypatch.setattr(collection, 'count_setup', lambda policy, pick: None)
    far = ({249, 250} - {near}).pop()
    returns = Returns(real_data, monkeypatch, {near: 3, far: 5}, front=near)
    room, orders = returns.run(decisions=4 * collection.SETUP_LIMIT)
    if counted:
        assert room in (ROOMS[near], ROOMS[far]) and orders <= 2 * collection.SETUP_LIMIT
    else:
        assert room is None


@pytest.mark.parametrize('claimed', [True, False])
@pytest.mark.parametrize('dex', [249, 243])
def test_a_copy_another_rung_withdrew_stays_when_a_return_makes_room_for_its_lead(real_data, monkeypatch, dex, claimed):
    """The PC class: a return whose lead is boxed makes room in a full party. A copy another rung withdrew
    for its own work (release.CLAIMS) goes last, so the two setups never send each other's copy back.
    Unclaimed, the same copy is the first to go, which shows the claim is what keeps it."""
    from pokesim.gen2.release import NPC_TRADE_CLAIM, claim
    from pokesim.gen2.teams import key
    returns = Returns(real_data, monkeypatch, {dex: 3})
    policy, snapshot = returns.policy, returns.snapshot
    sleeper = returns.sleepers[dex]
    snapshot.party.remove(sleeper)
    sleeper.box, sleeper.position = 0, 0
    snapshot.stored, snapshot.box_counts = [sleeper], [1] + [0] * 13
    copy = mon(real_data, 19, 7)
    copy.level = 5
    snapshot.party += [copy] + [mon(real_data, 16, 30 + i) for i in range(4)]
    if claimed:
        claim(policy.collection, NPC_TRADE_CLAIM, copy)
    goal = quests.legends(policy, snapshot, returns.Goal, returned={dex})
    team = policy.collection['activity_team']
    assert goal.key == 'collection_activity_team' and key(sleeper) in team and len(team) == 6
    assert (key(copy) in team) == claimed


def test_a_started_tower_challenge_holds_ahead_of_a_return(real_data, monkeypatch):
    """The Tower class: the challenge is written only when its rung is picked, and from then on it holds
    ahead of every rung (collection.holds), so a return's setup never cuts into the Tower team's."""
    if real_data.game != 'crystal':
        pytest.skip('Only Crystal has the Battle Tower')
    from pokesim.gen2.teams import key
    returns = Returns(real_data, monkeypatch, {249: 3}, front=None)
    policy, snapshot = returns.policy, returns.snapshot
    assert quests.legends(policy, snapshot, returns.Goal, returned={249}).key == 'collection_static_lead'
    partner = mon(real_data, 19, 7)
    partner.box, partner.position = 0, 0
    snapshot.stored, snapshot.box_counts = [partner], [1] + [0] * 13
    policy.monitor_tables = {}
    policy.collection['tower'] = {'team': [key(row) for row in snapshot.party[:2] + [partner]],
                                  'original': [key(row) for row in snapshot.party], 'cap': 50, 'entered': False,
                                  'returning': False, 'preparation_center': True}
    goal = collection.held(policy, snapshot, None, returns.Goal)
    assert goal.key == 'collection_activity_team' and goal.trip is None
    assert policy.collection['activity_team'] == policy.collection['tower']['team']


@pytest.mark.parametrize('near', ['trade', 'gift'])
def test_a_trade_whose_copy_waits_in_storage_is_priced_as_the_walk_to_its_trader(real_data, monkeypatch, near):
    """The copy an NPC trade asks for waits in the PC beside the player, and the trader is far away. Priced at
    the PC alone, the trade cut into the walk for Flash and ran first (silver-deep, Dec 22). The nearer trip runs."""
    from pokesim.gen2 import npc_trades
    from pokesim.gen2.collection import ERRAND_FRAMES
    from pokesim.planning.arbiter import Tier
    from pokesim.planning.values import NEW_ENTRY
    returns = Returns(real_data, monkeypatch, {249: 3})
    data, policy, snapshot = real_data, returns.policy, returns.snapshot
    trade = npc_trades.trades(data.game)[-1]
    copy = mon(data, trade.request, 7)
    copy.box, copy.position, copy.gender = 0, 0, 'Female'
    snapshot.stored, snapshot.box_counts, snapshot.owned = [copy], [1] + [0] * 13, set(range(1, 252)) - {trade.give}
    # Every other trade is done.
    monkeypatch.setattr(npc_trades, 'flags', lambda memory, data: ~(1 << trade.index))
    monkeypatch.setattr(collection, 'replace', lambda snapshot, **changes: SimpleNamespace(**{**vars(snapshot), **changes}))
    trader, tower = data.map_ids[trade.map_name], data.map_ids['SPROUT_TOWER_3F']
    maps = {trader: 4, tower: 30} if near == 'trade' else {trader: 30, tower: 4}
    policy.nav.walk = lambda snapshot, target: [None] * maps.get(target, 0)
    rungs = Rungs(policy, snapshot)
    rungs.offer('gifts', Tier.PROGRESS, NEW_ENTRY, ERRAND_FRAMES,
                lambda: returns.Goal('gift_hm05', 'Receive Flash', 'SPROUT_TOWER_3F', 1, 1))
    rungs.offer('npc_trades', Tier.PROGRESS, NEW_ENTRY, 2 * ERRAND_FRAMES,
                lambda: npc_trades.journey(policy, snapshot, SimpleNamespace(memory=b''), returns.Goal))
    offered = rungs.candidates[-1]
    assert offered.key == 'npc_trades:collection_npc_trade'
    assert offered.expected_frames == 2 * ERRAND_FRAMES + maps[trader] * collection.MAP_FRAMES
    assert rungs.decision().pick.goal.key == ('collection_npc_trade_pc' if near == 'trade' else 'gift_hm05')


def test_a_roaming_lead_is_priced_as_its_search(real_data, monkeypatch):
    returns = Returns(real_data, monkeypatch, {243: 3, 244: 5})
    policy, snapshot = returns.policy, returns.snapshot
    rungs = Rungs(policy, snapshot)
    rungs.offer('returned', *return_price(policy, snapshot, 243), LEGEND_FRAMES,
                lambda: quests.legends(policy, snapshot, returns.Goal, returned={243}))
    setup, = rungs.candidates
    assert rungs.offers[0].goal.key == 'collection_roam_lead'
    assert setup.key == 'returned:collection_roam_shift'
    assert setup.expected_frames == LEGEND_FRAMES + 3 * collection.MAP_FRAMES
