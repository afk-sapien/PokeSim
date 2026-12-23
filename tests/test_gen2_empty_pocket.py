"""A Gen II hunt with no ball it may throw goes on only as a trip to buy balls.

A Gold run hunted for hours inside a cave with an empty ball pocket and money in hand. The hunt counted on
the shop, because the money for balls was there, and the shop refused every trip out of a puzzle map.
"""
import inspect
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, errands, ledger, standdown
from pokesim.gen2.menus import Buy
from pokesim.gen2.policy import Goal, Policy
from pokesim.planning.arbiter import Tier
from pokesim.planning.stance import HUNT, STORY
from tests.test_gen2_errand_goal import deciding

PIDGEY = 16


@pytest.fixture
def run(data, monkeypatch):
    """A run with no ball on the first floor of Ice Path, whose only work is the Pokédex hunt there."""
    policy, step = deciding(data, monkeypatch)
    # deciding's own snapshot, which its step reads.
    snapshot = next(cell.cell_contents for cell in step.__closure__ if hasattr(cell.cell_contents, 'tiles'))
    for name, value in dict(map=data.map_ids['ICE_PATH_1F'], x=4, y=19, money=20000, badges=65535, can_catch=True,
                            pockets={'items': (), 'balls': ()}, owned=frozenset(), stored=(), daycare=(None, None),
                            objects=(), event=lambda name: True).items():
        setattr(snapshot, name, value)
    monkeypatch.setattr(collection, 'hunt_refused', lambda *args: False)
    policy.heal.offer = lambda policy, snapshot: (None, None)
    # The run has its field moves, so no partner trip comes before the hunt.
    policy.partner_goal = lambda *args, **kwargs: None
    policy.nav.toward = lambda *args, **kwargs: []
    # In front of the counter, which lies at one place in every mart a buy trip picks here.
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 3, 3)
    policy.collection['target'] = {'species': PIDGEY, 'time': 'any', 'map': snapshot.map, 'method': 'grass', 'chance': 30}
    hunt = Goal('collection_hunt', 'Search', data.maps[snapshot.map]['constant'], 5, 19, kind=HUNT, species=PIDGEY)
    policy.other = Goal('collection_wait', 'Other work', hunt.map_name, 4, 19)
    policy.work, policy.phase = hunt, 'hunt'

    def journey(view, mem):
        """The ladder's own offer of the run's work, and the other work when it is not offered."""
        rungs = collection.Rungs(policy, view)
        rungs.offer(policy.phase, Tier.PROGRESS, 1.0, 0, lambda: policy.work)
        pick = rungs.decision().pick
        policy.collection['phase'] = pick.source if pick else 'patrol'
        return pick.goal if pick else policy.other
    policy.journey = journey

    def decide():
        step()
        return policy.goal.key
    return SimpleNamespace(policy=policy, snapshot=snapshot, decide=decide, step=step)


def hunts(data):
    """One goal of each kind that goes out to catch, by the rung that offers it."""
    lead = Goal('legend_ho_oh', 'Seek', 'TIN_TOWER_ROOF', 9, 9, kind=HUNT, species=250)
    return {
        'pokedex': ('hunt', Goal('collection_hunt', 'Search', 'ICE_PATH_1F', 5, 19, kind=HUNT, species=PIDGEY)),
        'better': ('postgame', Goal('collection_fish', 'Search', 'ICE_PATH_1F', 5, 19, kind=HUNT, species=PIDGEY)),
        'shiny': ('postgame', Goal('collection_hunt', 'Search', 'ICE_PATH_1F', 5, 19, kind=HUNT)),
        'static': ('legends', lead),
        'static lead': ('legends', Goal('collection_static_lead', 'Lead', 'ICE_PATH_1F', 4, 19, trip=lead)),
        'beast': ('legends', Goal('collection_roam_shift', 'Head', 'ROUTE_42', 5, 5, species=243)),
        'celebi': ('legends', Goal('legend_celebi', 'Bring', 'ILEX_FOREST', 8, 23, species=251)),
        'lapras': ('lapras', Goal('collection_lapras', 'Catch', 'UNION_CAVE_B2F', 4, 31, species=131)),
    }


HUNTS = ['pokedex', 'better', 'shiny', 'static', 'static lead', 'beast', 'celebi', 'lapras']


@pytest.mark.parametrize('kind', HUNTS)
def test_every_kind_of_hunt_with_no_ball_buys_some_or_gives_way(run, data, kind):
    run.policy.phase, run.policy.work = hunts(data)[kind]
    assert run.decide() == 'buy_balls'
    run.snapshot.money = 0
    assert run.decide() == 'collection_wait'
    give(data, run.snapshot, 20)
    assert run.decide() == run.policy.work.key


def test_the_goals_that_go_out_to_catch_name_their_species(data, monkeypatch):
    """The quests' own goals, so the shared rule sees each of them. A story goal names none."""
    from pokesim.gen2 import quests
    from tests.test_gen2_return_balls import postgame
    ultra = data.items['ULTRA_BALL']
    for dex, key in quests.TRIP_KEYS.items():
        policy, snapshot = postgame(data, dex, 'missing', [(ultra, quests.ULTRA_STOCK)], 50000)
        goal = quests.legends(policy, snapshot, Goal)
        assert ((goal.trip or goal).key, (goal.trip or goal).species) == (key, dex)
    policy, snapshot = postgame(data, 249, 'returned', [(ultra, 20)], 50000, roaming=True)
    policy.returned = set()
    policy.nav.walk = lambda *args, **kwargs: []
    policy.nav.regions.route = lambda *args, **kwargs: []
    wanted = list(snapshot.roamers)
    assert quests.roam_search(policy, snapshot, wanted, Goal).species == 244
    snapshot.map = wanted[0]['map']
    policy.nav.local = lambda *args, **kwargs: ['up']
    goal = quests.roam_search(policy, snapshot, wanted, Goal)
    assert (goal.key, goal.species) == ('collection_roam_hunt', 244)


def test_the_friday_lapras_and_celebi_goals_name_their_species(data):
    from pokesim.gen2 import celebi, quests
    policy = Policy(data)
    policy.data = data
    lapras = SimpleNamespace(moves=(57,), species=131, egg=False)
    snapshot = SimpleNamespace(owned=set(), stored=(), party=[lapras], badges=65535, can_catch=True, objects=(),
                               map=data.map_ids['UNION_CAVE_1F'], items=(), daycare=(None, None),
                               event=lambda name: name in {'EVENT_GOT_HM03_SURF', 'EVENT_FOREST_IS_RESTLESS'})
    mem = SimpleNamespace(byte=lambda name: 5 if name == 'wCurDay' else 0)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(collection, 'wanted', lambda *args: True)
        goal = collection.lapras(policy, snapshot, mem, Goal)
    assert (goal.key, goal.species) == ('collection_lapras', 131)
    assert 'species=251' in inspect.getsource(celebi.journey)
    assert 'species=245' in inspect.getsource(quests.static_quest)


def test_a_search_that_may_not_throw_its_last_balls_buys_more_or_gives_way(run, data):
    # Three balls are the floor an ordinary catch keeps while money cannot buy it back.
    from pokesim.gen2 import kinds
    give(data, run.snapshot, 3)
    run.snapshot.money = 1000
    assert run.decide() == 'buy_balls'
    run.snapshot.money = 0
    assert run.decide() == 'collection_wait'
    row = {'species': PIDGEY, 'time': 'any', 'map': run.snapshot.map, 'method': 'grass', 'chance': 30}
    run.policy.no_room = lambda snapshot: False
    record = {'kind': 'quality', 'species': PIDGEY, 'row': row, 'shinies': 0}
    assert kinds.activity(record).done(run.policy, run.snapshot, record, 'day')
    # A species met once takes the last ball, and so does a shiny session.
    for kind in ('beast', 'static', 'shiny'):
        run.policy.phase, run.policy.work = hunts(data)[kind]
        assert run.decide() == run.policy.work.key


def test_a_beast_is_hunted_with_the_master_ball_alone(run, data):
    run.snapshot.pockets = {**run.snapshot.pockets, 'balls': ((data.items['MASTER_BALL'], 1),)}
    run.snapshot.money = 0
    beast = {'species': 243, 'level': 40, 'map': data.map_ids['ROUTE_42'], 'hp': 100}
    run.snapshot.roamers = (beast,)
    run.policy.phase, run.policy.work = hunts(data)['beast']
    assert run.decide() == 'collection_roam_shift'
    assert ledger.spare_throw(run.policy, run.snapshot, 243)
    # The static legends leave it to the beast, and an ordinary catch never throws it.
    for kind in ('static', 'pokedex'):
        run.policy.phase, run.policy.work = hunts(data)[kind]
        assert run.decide() == 'collection_wait'
    assert not ledger.spare_throw(run.policy, run.snapshot, 250)
    run.snapshot.roamers = ()
    run.policy.phase, run.policy.work = hunts(data)['static']
    assert run.decide() == 'legend_ho_oh'


def test_the_trip_to_a_legendary_may_throw_the_ultra_balls_kept_for_it(run, data, monkeypatch):
    from pokesim.gen2 import quests
    monkeypatch.setattr(quests, 'trip_due', lambda policy, snapshot: True)
    run.snapshot.pockets = {**run.snapshot.pockets, 'balls': ((data.items['ULTRA_BALL'], quests.ULTRA_STOCK),)}
    run.snapshot.money = 0
    lugia = quests.hunt(Goal('legend_lugia', 'Seek', 'ICE_PATH_1F', 5, 19), 249)
    run.policy.phase, run.policy.work = 'legends', lugia
    assert run.decide() == 'legend_lugia'
    run.policy.phase, run.policy.work = hunts(data)['pokedex']
    assert run.decide() == 'collection_wait'


def test_a_heal_with_no_route_does_not_hide_the_shop_from_an_empty_hunt(run, data):
    policy, waits = run.policy, {'heal'}
    heal = Goal('heal', 'Heal', 'MAHOGANY_POKECENTER_1F', 3, 3)
    policy.heal.offer = lambda policy, snapshot: (heal, None)
    policy.no_route_waiting = lambda goal: goal is not None and goal.key in waits
    assert run.decide() == 'buy_balls'
    # With no trip to be had the heal parks as before and nothing hunts.
    run.snapshot.money = 0
    assert run.decide() == 'collection_wait'
    # With balls the hunt runs past the waiting heal, and a heal that can be walked to comes first.
    give(data, run.snapshot, 20)
    assert run.decide() == 'collection_hunt'
    waits.clear()
    give(data, run.snapshot, 0)
    run.snapshot.money = 20000
    assert run.decide() == 'heal'


def test_a_heal_that_finds_no_route_stops_an_empty_hunt_before_it_walks(run, data, monkeypatch):
    """No wait is noted yet for the nurse no walk reaches. The hunt used to take over in that same step."""
    from pokesim.gen2 import flight
    policy, center = run.policy, data.map_ids['MAHOGANY_POKECENTER_1F']
    run.snapshot.map_name = 'ICE_PATH_1F'
    heal = Goal('heal', 'Heal', 'MAHOGANY_POKECENTER_1F', 3, 3)
    policy.heal.offer = lambda policy, snapshot: (heal, None)
    policy.nav.toward = lambda snapshot, target, *args, **kwargs: None if target == center else []
    monkeypatch.setattr(flight, 'shortcut', lambda *args: None)
    assert run.decide() == 'heal' and policy.mode == 'No route to Heal'
    assert run.decide() == 'buy_balls'


def test_the_shop_is_asked_as_the_rung_would_run_and_only_for_an_empty_hunt(run, data):
    policy, asked = run.policy, []
    restocks = type(policy.shop).restocks

    def ask(policy, snapshot):
        asked.append((policy.collection.get('phase'), policy.goal.key))
        return restocks(policy.shop, policy, snapshot)
    policy.shop.restocks = ask
    policy.collection['phase'] = 'legends'
    run.decide()
    assert asked == [('hunt', 'collection_hunt')]
    asked.clear()
    give(data, run.snapshot, 20)
    run.decide()
    assert asked == []


def test_a_hunt_the_shop_turns_away_after_all_stands_aside_until_that_changes(run, data):
    """The ladder's check and the step's own shop disagree. The hunt never walks, its own backoff is
    untouched, and it comes back when a ball is found or what the refusal rested on changes."""
    policy = run.policy
    policy.shop.restocks = lambda policy, snapshot: True
    offer, policy.shop.offer = policy.shop.offer, lambda policy, snapshot, empty=False: (None, None)
    policy.nav.toward = lambda *args, **kwargs: pytest.fail('an empty hunt walked')
    assert run.decide() == 'collection_hunt'
    policy.nav.toward = lambda *args, **kwargs: []
    assert [run.decide() for _ in range(3)] == ['collection_wait'] * 3
    tables = {name: policy.monitor_tables.get(name) for name in ('stood_down', 'stand_downs', 'progress_frames')}
    assert not any(tables.values()), tables
    give(data, run.snapshot, 5)
    assert run.decide() == 'collection_hunt'
    give(data, run.snapshot, 0)
    assert run.decide() == 'collection_wait'
    policy.shop.offer = offer
    run.snapshot.money += 1000
    assert run.decide() == 'buy_balls'


def test_ball_purchases_that_may_be_tried_again_let_the_hunt_back_in(run):
    policy = run.policy
    hunt = policy.work
    standdown.stand_down(policy, errands.BUY_KEY)
    collection.note_empty(policy, run.snapshot, hunt)
    assert collection.noted_empty(policy, run.snapshot, hunt) and run.decide() == 'collection_wait'
    standdown.monitor(policy).rows('stood_down').pop(errands.BUY_KEY)
    assert run.decide() == 'buy_balls'
    # The note also runs out by itself.
    collection.note_empty(policy, run.snapshot, hunt)
    policy.clock += collection.EMPTY_HUNT_FRAMES
    assert not collection.noted_empty(policy, run.snapshot, hunt)


def test_no_clerk_is_chosen_for_a_trip_while_its_purchases_stand_down(data):
    from pokesim.gen2 import quests
    from tests.test_gen2_return_balls import postgame
    policy, snapshot = postgame(data, 249, 'missing', [], 50000)
    trip = Goal('legend_lugia', 'Seek', 'WHIRL_ISLAND_LUGIA_CHAMBER', 9, 9, kind=HUNT, species=249)
    assert quests.ball_buy(policy, snapshot, trip) is not None
    standdown.stand_down(policy, errands.BUY_KEY)
    assert quests.ball_buy(policy, snapshot, trip) is None


def test_no_clerk_is_chosen_for_a_trip_with_the_money_the_breeding_funds_hold(data, monkeypatch):
    from pokesim.gen2 import breeding, quests
    from tests.test_gen2_return_balls import postgame
    policy, snapshot = postgame(data, 249, 'missing', [], ledger.BREEDING_FUNDS)
    trip = Goal('legend_lugia', 'Seek', 'WHIRL_ISLAND_LUGIA_CHAMBER', 9, 9, kind=HUNT, species=249)
    snapshot.daycare = (None, None)
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [('pair',)])
    assert quests.ball_buy(policy, snapshot, trip) is None
    snapshot.money += ledger.price(data, 'POKE_BALL')
    assert quests.ball_buy(policy, snapshot, trip) is not None
    # With no pairing waiting the same money buys.
    snapshot.money = ledger.BREEDING_FUNDS
    monkeypatch.setattr(breeding, 'pairings', lambda policy, snapshot: [])
    assert quests.ball_buy(policy, snapshot, trip) is not None


def test_a_contest_catch_is_no_hunt_of_the_guard(run, data):
    run.snapshot.bug_contest, run.snapshot.money = True, 0
    run.policy.phase = 'contest'
    run.policy.work = Goal('contest_search', 'Search the park', 'ICE_PATH_1F', 5, 19)
    assert run.decide() == 'contest_search'


def give(data, snapshot, count):
    snapshot.pockets = {**snapshot.pockets, 'balls': ((data.items['POKE_BALL'], count),) if count else ()}


@pytest.mark.parametrize('place', ['ICE_PATH_1F', 'ICE_PATH_B3F'])
def test_a_hunt_with_no_ball_leaves_the_puzzle_map_to_buy_and_comes_back(run, data, place):
    run.snapshot.map = data.map_ids[place]
    warp = data.maps[run.snapshot.map]['warps'][0]
    run.snapshot.x, run.snapshot.y = warp['x'], warp['y']
    assert run.decide() == 'buy_balls'
    # The trip holds until it bought, and the hunt goes on after it.
    assert run.decide() == 'buy_balls'
    give(data, run.snapshot, 20)
    assert run.decide() == 'collection_hunt'


def test_a_hunt_with_no_ball_and_no_money_past_the_reservations_stands_down(run):
    # The price of one Poké Ball is there, and a reservation holds it.
    run.snapshot.money = 1000
    assert run.decide() == 'buy_balls'
    run.policy.trip.end()
    from pokecore.gen2 import breeding
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(breeding, 'retrieval_cost', lambda data, snapshot: 5000)
        assert run.decide() == 'collection_wait'
    run.snapshot.money = 100
    assert run.decide() == 'collection_wait'


def test_a_hunt_with_no_ball_and_no_shop_in_reach_stands_down(run):
    run.policy.nav.walk = lambda *args, **kwargs: None
    assert run.decide() == 'collection_wait'


def test_a_hunt_with_no_ball_whose_shop_found_no_route_stands_down(run):
    # The regions join the shop, and no walk to it is found, so the trip gives way and nothing hunts without a ball.
    run.snapshot.map_name = 'ICE_PATH_1F'
    run.policy.nav.toward = lambda snapshot, target, *args, **kwargs: (
        [] if target == run.snapshot.map else None)
    from pokesim.gen2 import flight
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(flight, 'shortcut', lambda *args: None)
        assert run.decide() == 'buy_balls' and run.policy.mode == 'No route to Restock adventure supplies'
        assert run.decide() == 'collection_wait'


FISHING_BROKE = 'Fishing for a field-move partner with no ball and no way to buy one'
SURF, WHIRLPOOL, WATERFALL = 57, 250, 127


@pytest.fixture
def partner(run, data):
    """A run whose team lacks a field move, asking the story's own partner goal before its other work."""
    del run.policy.partner_goal
    run.snapshot.party = ()
    # Clair is not beaten yet, so nothing on the story's way needs Whirlpool or Waterfall.
    run.unset = {'EVENT_BEAT_CLAIR'}
    run.move = WHIRLPOOL
    # The field move asked for is the only one the team has to teach.
    run.snapshot.event = lambda name: name not in run.unset and (
        '_HM0' not in name or name.endswith(data.moves[run.move]['name'].upper()))
    run.snapshot.badges, run.snapshot.hall_of_fame_count = 127, 0
    run.snapshot.map_name = 'ICE_PATH_1F'
    run.policy.journey = lambda view, mem: run.policy.partner_goal(view, run.move) or run.policy.other
    return run


def test_a_partner_trip_with_no_ball_leaves_the_puzzle_map_to_buy(partner, data):
    assert partner.decide() == 'buy_balls'
    give(data, partner.snapshot, 20)
    assert partner.decide() == 'fish_surf'


def test_a_partner_trip_the_story_needs_keeps_the_sale_every_goal_has(partner, data):
    # Outside a puzzle map, where a broke run with an empty pocket sells a spare whatever its goal.
    partner.move = SURF
    partner.snapshot.map_name = 'VIOLET_MART'
    partner.snapshot.map, partner.snapshot.x, partner.snapshot.y = data.map_ids['VIOLET_MART'], 3, 5
    partner.snapshot.money = 0
    nugget = data.items['NUGGET']
    partner.snapshot.items = ((nugget, 1),)
    partner.snapshot.pockets = {'items': partner.snapshot.items, 'balls': ()}
    assert partner.decide() == 'sell_supplies'
    assert partner.policy.shop.purchase == (nugget, 1)


@pytest.mark.parametrize('move, unset, badges, fame, needed', [
    (SURF, {'EVENT_BEAT_CLAIR'}, 15, 0, True),
    (WHIRLPOOL, {'EVENT_BEAT_CLAIR'}, 127, 0, False),
    (WHIRLPOOL, set(), 127, 0, True),
    (WHIRLPOOL, set(), 255, 0, False),
    (WATERFALL, {'EVENT_BEAT_CLAIR'}, 127, 0, False),
    (WATERFALL, set(), 255, 0, True),
    (WATERFALL, set(), 255, 1, False)])
def test_a_partner_trip_nothing_can_arm_gives_way_until_the_story_needs_it(partner, monkeypatch, move, unset, badges, fame, needed):
    from pokesim.gen2 import flight
    monkeypatch.setattr(flight, 'shortcut', lambda *args: None)
    partner.move, partner.unset = move, unset
    partner.snapshot.badges, partner.snapshot.hall_of_fame_count, partner.snapshot.money = badges, fame, 0
    assert partner.decide() == ('fish_surf' if needed else 'collection_wait')
    # A stall report names what the run lacks.
    assert (partner.policy.mode == FISHING_BROKE) is needed


@pytest.mark.parametrize('move, after', [(WHIRLPOOL, 'collection_wait'), (SURF, 'fish_surf')])
def test_a_partner_trip_whose_shop_found_no_route_gives_way_or_fishes_on(partner, monkeypatch, move, after):
    from pokesim.gen2 import flight
    monkeypatch.setattr(flight, 'shortcut', lambda *args: None)
    partner.move = move
    behind = {partner.policy.data.map_ids[name] for name in ('OLIVINE_CITY', 'ICE_PATH_1F')}
    partner.policy.nav.toward = lambda snapshot, target, *args, **kwargs: [] if target in behind else None
    assert partner.decide() == 'buy_balls' and partner.policy.mode == 'No route to Restock adventure supplies'
    assert [partner.decide() for _ in range(3)] == [after] * 3


def test_a_waterfall_trip_that_gives_way_leaves_whirlpool_its_lesson(partner, data):
    # Both machines are in the bag, and the one member can learn Whirlpool alone, which the Dragon's Den needs.
    # Waterfall's turn comes first once the Move Deleter is in reach.
    from pokesim.gen2.menus import Teach
    kingler = 99
    assert {WHIRLPOOL, WATERFALL} & set(data.species[kingler]['machines']) == {WHIRLPOOL}
    partner.snapshot.event = lambda name: name != 'EVENT_BEAT_CLAIR' and (
        '_HM0' not in name or name.endswith(('WHIRLPOOL', 'WATERFALL')))
    partner.snapshot.money = 0
    partner.snapshot.party = (SimpleNamespace(species=kingler, moves=(33, 43, 0, 0), egg=False),)
    partner.policy.level_lead = partner.policy.field_cure = lambda snapshot: None
    partner.policy.completed['ice_path'] = True
    partner.step()
    assert partner.policy.menu == Teach(WHIRLPOOL, 0)


def test_a_hunt_with_no_ball_outside_buys_with_only_hunts_to_do(run, data):
    run.snapshot.map = data.map_ids['ROUTE_44']
    run.snapshot.x, run.snapshot.y = 56, 8
    assert run.decide() == 'buy_balls'


@pytest.mark.parametrize('machine, released', [('TM08', False), ('TM08', True), ('TM06', True)])
def test_a_ball_sale_keeps_the_machine_a_quest_still_asks_for(run, data, machine, released):
    from pokesim.gen2.quests import rock_smash_task
    geodude = SimpleNamespace(species=74, moves=(33,), egg=False)
    run.snapshot.map = data.map_ids['ROUTE_44']
    run.snapshot.x, run.snapshot.y, run.snapshot.money = 56, 8, 0
    run.snapshot.event = lambda name: name != 'EVENT_RELEASED_THE_BEASTS' or released
    item = data.items[machine]
    run.snapshot.items = ((item, 1),)
    run.snapshot.owned = frozenset(data.species)
    run.policy.goal = Goal('fish_surf', 'Fish', 'ROUTE_44', 56, 8)
    goal, commit = run.policy.shop.offer(run.policy, run.snapshot)
    # Crystal's beasts wake without the rock, and the Battle Tower prepares Toxic.
    if machine == 'TM08' and (released or data.game == 'crystal'):
        commit()
        assert goal.key == 'sell_supplies' and run.policy.shop.purchase == (item, 1)
    else:
        assert goal is None
    if machine == 'TM08':
        assert rock_smash_task(run.policy, SimpleNamespace(party=(geodude,), items=run.snapshot.items)).move == 249


@pytest.mark.parametrize('machine, method', [('TM02', 'headbutt'), ('TM08', 'rock smash')])
def test_a_ball_sale_keeps_the_machine_a_field_hunt_still_asks_for(run, data, machine, method):
    # No shop and no person the bot visits gives these machines again.
    run.snapshot.map = data.map_ids['ROUTE_44']
    run.snapshot.x, run.snapshot.y, run.snapshot.money = 56, 8, 0
    item = data.items[machine]
    run.snapshot.items = ((item, 1),)
    run.policy.goal = Goal('fish_surf', 'Fish', 'ROUTE_44', 56, 8)
    everything = frozenset(data.species)
    for species in {row['species'] for row in data.encounters if row['method'] == method}:
        run.snapshot.owned = everything - {species}
        assert run.policy.shop.offer(run.policy, run.snapshot)[0] is None
    run.snapshot.owned = everything
    goal, commit = run.policy.shop.offer(run.policy, run.snapshot)
    commit()
    assert goal.key == 'sell_supplies' and run.policy.shop.purchase == (item, 1)


@pytest.mark.parametrize('balls, kind', [(0, STORY), (4, HUNT)])
def test_a_story_goal_and_a_hunt_with_a_ball_stay_inside_the_puzzle_map(run, data, balls, kind):
    give(data, run.snapshot, balls)
    goal = Goal('work', 'Work', data.maps[run.snapshot.map]['constant'], 5, 19, kind=kind,
                species=PIDGEY if kind is HUNT else None)
    run.policy.journey = lambda view, mem: goal
    assert run.decide() == 'work'


def test_asking_whether_a_shop_trip_can_be_had_writes_nothing(run):
    shop = run.policy.shop

    def saved():
        # Reading a table the run has not used yet leaves it there empty.
        return shop.state_dict(), {name: table for name, table in run.policy.monitor_tables.items() if table}
    before = saved()
    assert shop.restocks(run.policy, run.snapshot)
    assert saved() == before


def test_a_purchase_that_keeps_failing_stands_the_ball_trip_and_its_hunt_down(run):
    policy, snapshot = run.policy, run.snapshot
    presses = 0
    for _ in range(10):
        if run.decide() != 'buy_balls':
            break
        policy.shop.offer(policy, snapshot, empty=True)[1]()
        policy.interaction = 'buy_balls'
        policy.menu = None
        policy.shop.act(policy, snapshot)
        # The clerk never sells: the press opened a Buy menu that bought nothing.
        presses += isinstance(policy.menu, Buy)
        policy.menu = policy.interaction = None
    assert presses == errands.BUY_TRIES
    assert [run.decide() for _ in range(5)] == ['collection_wait'] * 5
    # The trip may be tried again once the stand-down ran out.
    policy.clock += standdown.STAND_DOWN + 1
    assert run.decide() == 'buy_balls'


def bought(run, buy):
    """End the purchase ``buy`` as one the clerk served."""
    buy.step = lambda snapshot, mem: 'b'
    buy.result = SimpleNamespace(completed=True)
    run.policy.menu = buy
    type(run.policy).menu_step(run.policy, run.snapshot, None)
    run.policy.menu = run.policy.interaction = None


def test_a_purchase_that_works_clears_the_failed_tries(run):
    policy, snapshot = run.policy, run.snapshot
    for _ in range(3 * errands.BUY_TRIES):
        assert run.decide() == 'buy_balls'
        policy.interaction = 'buy_balls'
        policy.shop.offer(policy, snapshot, empty=True)[1]()
        policy.shop.act(policy, snapshot)
        assert isinstance(policy.menu, Buy)
        bought(run, policy.menu)


def test_a_potion_bought_between_failed_ball_purchases_keeps_their_count(run, data):
    policy, snapshot = run.policy, run.snapshot
    presses = 0
    for _ in range(10):
        if run.decide() != 'buy_balls':
            break
        policy.shop.offer(policy, snapshot, empty=True)[1]()
        policy.interaction, policy.menu = 'buy_balls', None
        policy.shop.act(policy, snapshot)
        presses += isinstance(policy.menu, Buy)
        bought(run, Buy(data.items['POTION'], 1, 0))
    assert presses == errands.BUY_TRIES
    assert run.decide() == 'collection_wait'
