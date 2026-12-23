from dataclasses import replace
import json
import random
from types import SimpleNamespace

import pytest

from pokesim.planning import values
from pokesim.policies.collection import Collection, held_count
from pokesim.policies.director import AdventureDirector
from pokesim.policies.battle import choose_battle
from pokesim.policies.progression import Goal
from pokesim.runtime.participant import Participant
from test_collection import state, sid
from test_strategy import mon
from pokesim.strategy_data import ITEMS, MAPS


def test_repeat_project_counts_its_catch_receipts_and_survives_reload():
    target = sid(69)
    s = state(owned=frozenset({1, 69}), stored_pokemon=((0, target, 5, ''),))
    c = Collection()
    c.project = {'species': target, 'method': 'grass', 'map': MAPS['ROUTE_1'],
                 'repeat': True, 'initial_count': 1, 'catch_goal': 2, 'key': 'repeat'}
    c.remaining = 36000
    c.observe(s)
    c.observe(replace(s, frame=60, in_battle=1, stored_pokemon=s.stored_pokemon * 2), caught=target)
    assert c.project is not None and c.project['gains']['catches'] == 1
    restored = Collection()
    restored.load(c.state_dict())
    restored.observe(replace(s, frame=120))
    assert restored.project is not None
    # A catch of another species is not this repeat's.
    restored.observe(replace(s, frame=300, in_battle=1), caught=sid(16))
    assert restored.project is not None
    restored.observe(replace(s, frame=360, in_battle=1, stored_pokemon=s.stored_pokemon * 3), caught=target)
    assert restored.project is None
    assert restored.director.completed['collection'] == 1


def test_a_repeat_counts_its_catch_after_the_pc_releases_the_older_copy():
    # A DV hunt caught its target while a release visit set the hunt aside, and the PC then released the
    # older copy. The copies held were back where the hunt began, so the hunt booked no catch and ran on.
    target = sid(69)
    old, new = (4, target, 30, ''), (2, target, 25, '')
    s = state(owned=frozenset({1, 69}), stored_pokemon=(old,))
    c = Collection()
    c.project = {'species': target, 'method': 'grass', 'map': MAPS['ROUTE_1'], 'dv_hunt': True,
                 'repeat': True, 'initial_count': 1, 'catch_goal': 1, 'key': 'repeat'}
    c.remaining = 36000
    c.observe(s)
    c.observe(replace(s, frame=60, in_battle=1, stored_pokemon=(old, new)), suspended=True, caught=target)
    c.observe(replace(s, frame=120, stored_pokemon=(new,)), suspended=True)
    assert held_count(replace(s, stored_pokemon=(new,)), target) == c.project['initial_count']
    c.observe(replace(s, frame=180, stored_pokemon=(new,)))
    assert c.project is None
    assert c.history[-1].startswith('Completed')
    assert c.director.completed['collection'] == 1


def test_repeat_catching_uses_normal_balls_with_a_bounded_attempt_budget():
    target = sid(69)
    me = mon(level=100, hp=200, max_hp=200, moves=(33,), pp=(35,))
    enemy = mon(species=target, level=5, hp=10, max_hp=10, moves=(), pp=())
    s = state(party=(me,), owned=frozenset({1, 69}), in_battle=1)
    assert choose_battle(s, me, enemy, 0, repeat_species=target).kind == 'item'
    assert choose_battle(s, me, enemy, 0, repeat_species=target, catch_attempts=5).kind != 'item'
    only_master = replace(s, items=((ITEMS['MASTER_BALL'], 1),))
    assert choose_battle(only_master, me, enemy, 0, repeat_species=target).kind != 'item'


def test_known_species_are_proposed_as_repeat_expeditions(monkeypatch):
    target = sid(69)
    c = Collection()
    c.completed_champion = True
    monkeypatch.setattr(c, 'sources', lambda: {target: [{'method': 'grass', 'map': MAPS['ROUTE_1'], 'level': 3}]})
    monkeypatch.setattr(c, 'available', lambda s, source: True)
    captured = []
    def select(options, projects):
        captured.extend((option, projects[option.key]) for option in options)
        return next(project for project in projects.values() if project.get('repeat'))
    monkeypatch.setattr(c.director, 'select', select)
    nav = SimpleNamespace(distance_lookup=lambda *args: lambda points: 10, can_surf=True, visits={}, path=[], blocked={})
    s = state(map=MAPS['ROUTE_1'], owned=frozenset(range(1, 152)), money=50000)
    c.choose(s, nav, random.Random(1), Goal('collect_plan', '', ''))
    assert c.project['species'] == target and c.project['repeat']
    assert c.project['initial_count'] == 0
    assert any(option.value > 0 and project.get('repeat') for option, project in captured)


def test_compact_and_complete_box_views_do_not_double_count():
    target = sid(69)
    s = state(boxed_pokemon=((target, 5),), stored_pokemon=((0, target, 5, ''),))
    assert held_count(s, target) == 1
    assert held_count(replace(s, stored_pokemon=()), target) == 1


def test_peer_requests_are_not_checkpoint_state():
    c = Collection()
    c.set_demand({69: 2})
    assert c.demand() == {69: 2}
    restored = Collection()
    restored.load(c.state_dict())
    assert restored.demand() == {}


def test_peer_requests_take_priority_over_routine_repeat_hunts(monkeypatch):
    c = Collection()
    c.completed_champion = True
    c.set_demand({69: 2})
    sources = {sid(dex): [{'method': 'grass', 'map': MAPS['ROUTE_1'], 'level': 3}]
               for dex in (16, 69)}
    monkeypatch.setattr(c, 'sources', lambda: sources)
    monkeypatch.setattr(c, 'available', lambda s, source: True)
    captured = []
    def select(options, projects):
        # Only the two hunts, so the rods and the rest of the plan take no part.
        hunts = [option for option in options if projects[option.key]['method'] == 'grass']
        captured.extend(hunts)
        return AdventureDirector.select(hunts, projects)
    monkeypatch.setattr(c.director, 'select', select)
    nav = SimpleNamespace(distance_lookup=lambda *args: lambda points: 10, can_surf=True, visits={}, path=[], blocked={})
    c.choose(state(map=MAPS['ROUTE_1'], owned=frozenset(range(1, 152)), money=50000),
             nav, random.Random(1), Goal('collect_plan', '', ''))
    assert c.project['species'] == sid(69) and c.project['needed_capture']
    # The routine hunt is still offered, and a requested copy is worth a new entry to it. No Pidgey is held,
    # so the routine hunt has no tail: any copy the PC keeps passes, and it is rated as one (values.hunt_catch
    # at chance 1), not SMALL.
    assert sorted(option.value for option in captured) == [values.hunt_catch(1.0, 1.0, 1), values.NEW_ENTRY]


def needed_hunt(target):
    return {'species': target, 'method': 'grass', 'map': MAPS['ROUTE_1'], 'repeat': True,
            'needed_capture': True, 'dv_hunt': False, 'initial_count': 1, 'catch_goal': 1, 'key': 'needed'}


def test_a_copy_for_a_peer_is_hunted_only_while_its_battles_would_keep_the_worst_copy(monkeypatch):
    from pokesim.policies.collection import improves
    from pokesim.policies.strategic import StrategicPolicy
    from test_duplicates import stored
    policy = StrategicPolicy(1)
    c = policy.collection
    c.completed_champion = True
    c.set_demand({69: 2})
    monkeypatch.setattr(c, 'sources', lambda: {sid(69): [{'method': 'grass', 'map': MAPS['ROUTE_1'], 'level': 3}]})
    monkeypatch.setattr(c, 'available', lambda s, source: True)
    # One Bellsprout, and eleven spare Pidgeys with the best DVs.
    copies = [stored(0, species=sid(69), level=10), *(stored(1 + i, species=sid(16), level=30, dvs=(15,) * 5)
                                                       for i in range(12))]

    def view(boxes):
        return state(map=MAPS['ROUTE_1'], owned=frozenset(range(1, 152)), money=50000, box_counts=boxes,
                     hall_of_fame_count=1, stored_details=tuple(copies),
                     stored_pokemon=tuple((p.box, p.species, p.level, p.nick) for p in copies))

    def hunted(s):
        captured = []

        def select(options, projects):
            captured.extend(projects[option.key] for option in options if projects[option.key]['method'] == 'grass')
            return None
        monkeypatch.setattr(c.director, 'select', select)
        nav = SimpleNamespace(distance_lookup=lambda *args: lambda points: 10, can_surf=True, visits={}, path=[],
                              blocked={})
        # The empty draw before is not kept, so the plan is drawn again.
        c.idle_token = None
        c.choose(s, nav, random.Random(1), Goal('collect_plan', '', ''))
        return [project['needed_capture'] for project in captured if project['species'] == sid(69)]

    # With one free slot, the visit a catch brings releases ten of the Pidgeys, each rarer than every wild
    # Bellsprout, so the battle runs from the worst one and from a perfect one too (pcvalue.pushes_out).
    # The hunt for the peer's copy waits, and so does the routine repeat hunt, since no met copy can pass.
    full = view((20,) * 11 + (19,))
    assert not improves(full, sid(69), (0,) * 5, policy.catch_rating(full))
    assert not improves(full, sid(69), (15,) * 5, policy.catch_rating(full))
    assert hunted(full) == []
    roomy = view((10,) * 12)
    assert improves(roomy, sid(69), (0,) * 5, policy.catch_rating(roomy))
    assert hunted(roomy) == [True]


def test_a_battle_keeps_every_copy_its_gen1_hunt_opened_for(monkeypatch):
    # The Gen I twin of test_gen2_release's test_a_battle_keeps_every_copy_its_hunt_opened_for. A linked
    # adventure lacks Bellsprout, so the PC keeps two whatever their rank: its own and one to give
    # (pcvalue.rate). The hunt for a copy opened only while the PC held fewer than the one asked for, so
    # with one held it never opened, though its battle would keep any copy it met. The hunt opens while
    # the PC holds fewer copies than it keeps whatever their rank, and its battle keeps what it meets.
    from pokesim.policies.collection import improves
    from pokesim.policies.strategic import StrategicPolicy
    from test_duplicates import stored
    target = sid(69)
    policy = StrategicPolicy(1)
    c = policy.collection
    c.completed_champion = True
    c.set_demand({69: 1})
    monkeypatch.setattr(c, 'sources', lambda: {target: [{'method': 'grass', 'map': MAPS['ROUTE_1'], 'level': 3}]})
    monkeypatch.setattr(c, 'available', lambda s, source: True)
    # Rarer than the held copy of 8s, but not twice as rare, and commoner than it (test_collection).
    held, better, worse = (0, 8, 8, 8, 8), (0, 0, 0, 13, 15), (0, 2, 2, 2, 2)

    def view(*dvs):
        copies = [stored(position, species=target, dvs=each) for position, each in enumerate(dvs)]
        return state(map=MAPS['ROUTE_1'], owned=frozenset(range(1, 152)), money=50000, box_counts=(10,) * 12,
                     hall_of_fame_count=1, stored_details=tuple(copies),
                     stored_pokemon=tuple((p.box, p.species, p.level, p.nick) for p in copies))

    def hunted(s):
        captured = []

        def select(options, projects):
            captured.extend(projects[option.key] for option in options if projects[option.key]['method'] == 'grass')
            return None
        monkeypatch.setattr(c.director, 'select', select)
        nav = SimpleNamespace(distance_lookup=lambda *args: lambda points: 10, can_surf=True, visits={}, path=[],
                              blocked={})
        c.idle_token = None
        c.choose(s, nav, random.Random(1), Goal('collect_plan', '', ''))
        return [project['needed_capture'] for project in captured if project['species'] == target]

    def keeps(s, dvs):
        return improves(s, target, dvs, policy.catch_rating(s))

    one = view(held)
    assert hunted(one) == [True]
    assert keeps(one, better) and keeps(one, worse)
    # With the copy for trade held, the hunt closes, and a copy must be twice as rare as the best held.
    two = view(held, worse)
    assert hunted(two) == [False]
    assert not keeps(two, better)


def reserve_views():
    """A policy whose linked adventure asks for two Bellsprout while one is held, with eleven worst spare Pidgeys
    that may go for any copy, and two views of its game with a full party: one with room in the boxes and one
    with a single free slot, the last a catch may fill. That slot takes only an upgrade (pcvalue.reserve_allows),
    so the battle runs from every copy that is not rarer than the held one."""
    from pokesim.policies.strategic import StrategicPolicy
    from test_duplicates import stored
    policy = StrategicPolicy(1)
    policy.collection.completed_champion = True
    policy.collection.set_demand({69: 2})
    copies = [stored(0, species=sid(69), level=10), *(stored(1 + i, species=sid(16), level=30, dvs=(0,) * 5)
                                                       for i in range(11))]
    party = tuple(mon(hp=100, max_hp=100, level=40) for _ in range(6))

    def view(boxes):
        return state(map=MAPS['ROUTE_1'], owned=frozenset(range(1, 152)), money=50000, box_counts=boxes,
                     party=party, hall_of_fame_count=1, stored_details=tuple(copies),
                     stored_pokemon=tuple((p.box, p.species, p.level, p.nick) for p in copies))
    return policy, view((10,) * 12), view((20,) * 11 + (19,))


def peer_hunts(monkeypatch, c, s):
    """Whether each hunt the next draw offers for Bellsprout on ``s`` is one for a linked adventure's copy."""
    monkeypatch.setattr(c, 'sources', lambda: {sid(69): [{'method': 'grass', 'map': MAPS['ROUTE_1'], 'level': 3}]})
    monkeypatch.setattr(c, 'available', lambda s, source: True)
    captured = []

    def select(options, projects):
        captured.extend(projects[option.key] for option in options if projects[option.key]['method'] == 'grass')
        return None
    monkeypatch.setattr(c.director, 'select', select)
    nav = SimpleNamespace(distance_lookup=lambda *args: lambda points: 10, can_surf=True, visits={}, path=[], blocked={})
    c.idle_token = None
    c.choose(s, nav, random.Random(1), Goal('collect_plan', '', ''))
    return [project['needed_capture'] for project in captured if project['species'] == sid(69)]


def test_a_peer_hunt_opens_only_while_its_battle_keeps_the_worst_copy_it_may_meet(monkeypatch):
    # The room test let one more copy in, since every Pidgey the visit would release may go for any copy. The
    # battle asks pcvalue.worth, whose reserve rule takes only an upgrade into the last slot, so it ran from every
    # copy but a rarer one. The hunt asks the battle's own test with the worst copy a wild battle may bring.
    from pokesim.policies.collection import improves
    policy, roomy, last_slot = reserve_views()
    c = policy.collection
    assert not improves(last_slot, sid(69), (0,) * 5, policy.catch_rating(last_slot))
    assert not c.keeps_worst_copy(last_slot, sid(69))
    assert True not in peer_hunts(monkeypatch, c, last_slot)
    assert c.keeps_worst_copy(roomy, sid(69))
    assert peer_hunts(monkeypatch, c, roomy) == [True]
    # Before the Champion the battle takes a copy for trade only when it is rarer than the held one
    # (pcvalue.STORY_FIRST), so the hunt waits for the Hall of Fame.
    story = replace(roomy, hall_of_fame_count=0)
    assert not improves(story, sid(69), (8,) * 5, policy.catch_rating(story))
    assert not c.keeps_worst_copy(story, sid(69))


def test_a_peer_hunt_whose_battle_refuses_its_target_ends_and_does_not_reopen(monkeypatch):
    # A peer hunt went on to three times its price after its battles began running from every copy, and the
    # same hunt opened again 642 frames after it ended. Now the battle's refusal asks the shared test, the hunt
    # ends out of the battle with its frames booked, and the draw does not offer it while the test says no.
    from pokesim import pcvalue
    policy, roomy, last_slot = reserve_views()
    c = policy.collection
    c.project = needed_hunt(sid(69))
    c.remaining = 36000
    c.observe(roomy)
    fight = replace(last_slot, frame=120, in_battle=1)
    assert c.repeat_target(sid(69), MAPS['ROUTE_1'], fight, (0, 2, 2, 2, 2), policy.catch_rating(fight)) is None
    assert c.refusal == pcvalue.UPGRADE_ONLY
    c.observe(fight)
    assert c.project is not None, 'the battle is not left'
    c.observe(replace(last_slot, frame=240))
    assert c.project is None
    assert c.history[-1].startswith('Changed plan')
    assert True not in peer_hunts(monkeypatch, c, replace(last_slot, frame=240 + 642))


def test_a_refused_copy_does_not_end_a_dv_hunt():
    # A DV hunt runs from most copies it meets by design, so only a peer hunt asks the shared test.
    policy, _, last_slot = reserve_views()
    c = policy.collection
    c.project = {**needed_hunt(sid(69)), 'needed_capture': False, 'dv_hunt': True, 'key': 'quality'}
    c.remaining = 36000
    c.observe(last_slot)
    fight = replace(last_slot, frame=120, in_battle=1)
    assert c.repeat_target(sid(69), MAPS['ROUTE_1'], fight, (0, 2, 2, 2, 2), policy.catch_rating(fight)) is None
    c.observe(fight)
    c.observe(replace(last_slot, frame=240))
    assert c.project is not None


def refused_peer_hunt(in_battle):
    """A peer hunt for Bellsprout whose battle at frame 120, wild (1) or a trainer's (2), refused a copy
    with one box slot free, and the collection that ran it."""
    policy, roomy, last_slot = reserve_views()
    c = policy.collection
    c.project = needed_hunt(sid(69))
    c.remaining = 36000
    c.observe(roomy)
    fight = replace(last_slot, frame=120, in_battle=in_battle)
    assert c.repeat_target(sid(69), MAPS['ROUTE_1'], fight, (0, 2, 2, 2, 2), policy.catch_rating(fight)) is None
    c.observe(fight)
    return c, roomy, last_slot


def test_a_trainer_battle_does_not_end_a_peer_hunt():
    # A trainer's copy is never the hunt's target, so its refusal ends nothing, as only a wild battle's
    # refusal closes a legendary return.
    c, _, last_slot = refused_peer_hunt(in_battle=2)
    c.observe(replace(last_slot, frame=240))
    assert c.project is not None and not c.project.get('unkept')


def test_a_peer_hunt_ended_by_its_battle_books_the_read_it_ends_on():
    from pokesim.policies.collection import budget_key
    c, _, last_slot = refused_peer_hunt(in_battle=1)
    key = budget_key(needed_hunt(sid(69)))
    before = c.director.monitor.spent(key)
    c.observe(replace(last_slot, frame=240))
    assert c.project is None
    assert c.director.monitor.spent(key) == before + 120


def test_a_peer_hunt_goes_on_when_its_test_says_yes_again_before_it_ends():
    # A slot freed, or a note raised the demand, between the battle and the read out of it, so the battle
    # would keep the worst copy again and the hunt is no longer one that runs from its target.
    c, roomy, _ = refused_peer_hunt(in_battle=1)
    c.observe(replace(roomy, frame=240))
    assert c.project is not None and not c.project.get('unkept')


def test_demand_keeps_needed_copies_without_blocking_all_duplicate_cleanup():
    from pokesim.policies.strategic import StrategicPolicy
    from test_duplicates import snapshot, stored
    policy = StrategicPolicy(1)
    copies = [stored(i, species=sid(69), level=10 + i) for i in range(3)]
    copies += [stored(3, species=sid(16), level=30), stored(4, species=sid(16), level=40)]
    # Nine free slots, so a refill to BOX_REFILL frees one.
    s = replace(snapshot(copies), box_counts=(20,) * 11 + (11,))
    policy.collection.set_demand({69: 3})
    assert policy._release_target(s) == (0, 3), 'the needed copies wait behind every spare'
    policy.collection.set_demand({69: 2})
    # The third Bellsprout is a spare now, but linked demand still prices it above the Pidgey.
    assert policy._release_target(s) == (0, 3)
    assert policy._release_target(replace(snapshot(copies[:3] + copies[4:]), box_counts=s.box_counts)) == (0, 0)


def test_a_hunt_stocks_thirty_balls_only_while_the_purse_stays_above_funds_needed():
    from pokesim.policies.shopping import ShoppingController
    from pokesim.policies.ledger import funds_needed
    hunt = {'method': 'grass', 'species': sid(16), 'map': MAPS['ROUTE_1'], 'repeat': True, 'key': 'hunt'}
    stock = [ITEMS['ULTRA_BALL']]
    rich = state(money=100000, items=((ITEMS['ULTRA_BALL'], 15), (ITEMS['POTION'], 3)))
    assert ShoppingController.item_for(rich, stock, 'collect_hunt', hunt) == ITEMS['ULTRA_BALL']
    assert ShoppingController.item_for(rich, stock, 'collect_hunt', None) is None
    full = replace(rich, items=((ITEMS['ULTRA_BALL'], 30), (ITEMS['POTION'], 3)))
    assert ShoppingController.item_for(full, stock, 'collect_hunt', hunt) is None
    tight = replace(rich, money=funds_needed(rich) + 1000)
    assert ShoppingController.item_for(tight, stock, 'collect_hunt', hunt) is None
    # Below the collecting 15 the cash reserve alone still decides.
    low = replace(tight, items=((ITEMS['ULTRA_BALL'], 9), (ITEMS['POTION'], 3)))
    assert ShoppingController.item_for(low, stock, 'collect_hunt', hunt) == ITEMS['ULTRA_BALL']


def test_a_hunt_does_not_start_a_mart_trip_its_purse_cannot_fund():
    from pokesim.policies.shopping import ShoppingController
    hunt = {'method': 'grass', 'species': sid(58), 'map': MAPS['ROUTE_1'], 'repeat': True, 'key': 'hunt'}
    goal = Goal('collect_hunt', 'Hunt', 'Hunt')

    def plan(money, balls, project=hunt):
        s = state(map=MAPS['ROUTE_1'], money=money, items=((ITEMS['POKE_BALL'], balls), (ITEMS['POTION'], 3)))
        return ShoppingController().plan(s, goal, project, requested_goal=goal.key, healing=False,
                                         in_league=False, has_pokedex=True, completed_champion=True)
    assert plan(100000, 7).goal.key == 'restock'
    # Seven balls hunt on without a trip that would come back with one or two.
    short = plan(500, 7)
    assert short.goal is goal and short.abandon is None
    # Below the five a hunt needs to start, it ends so a rematch can refill the purse.
    broke = plan(500, 3)
    assert broke.goal is goal and broke.abandon == 'The purse cannot buy the balls this hunt needs'
    # Outside a hunt the trip is planned as before.
    assert plan(500, 3, project=None).goal.key == 'restock'


@pytest.mark.parametrize('repeat', [True, False])
@pytest.mark.parametrize('money, reached', [(11099, False), (700, False), (450, True), (100, True)])
def test_a_hunt_with_no_ball_and_no_shop_that_sells_one_ends(repeat, money, reached):
    from pokesim.policies.shopping import ShoppingController
    hunt = {'method': 'grass', 'species': sid(58), 'map': MAPS['ROUTE_1'], 'repeat': repeat, 'key': 'hunt'}
    goal = Goal('collect_hunt', 'Hunt', 'Hunt')

    def plan(balls=0, money=money, reached=reached, project=hunt, healing=False):
        items = ((ITEMS['POTION'], 3),) + (((ITEMS['POKE_BALL'], balls),) if balls else ())
        s = state(map=MAPS['ROUTE_1'], money=money, items=items)
        return ShoppingController().plan(s, goal, project, requested_goal=goal.key, healing=healing, in_league=False,
                                         has_pokedex=True, completed_champion=True,
                                         reach=lambda targets: targets[0] if reached else None)
    ended = plan()
    assert ended.goal is goal and ended.abandon
    # A shop in reach that sells a ball the purse can pay for is a trip, and a ball in hand or a heal on the
    # way leaves the hunt alone. So does the Safari Zone, which gives its own balls.
    assert plan(money=11099, reached=True).goal.key == 'restock'
    assert plan(balls=12).abandon is None
    assert plan(project={**hunt, 'method': 'safari', 'repeat': False}).abandon is None
    if not repeat:
        assert plan(healing=True).abandon is None


@pytest.mark.parametrize('dex, project', [
    (58, {'method': 'grass', 'map': MAPS['ROUTE_1']}), (58, {'method': 'grass', 'map': MAPS['ROUTE_1'], 'repeat': True}),
    (72, {'method': 'surf', 'map': MAPS['ROUTE_1']}), (129, {'method': 'fish', 'map': MAPS['ROUTE_1'], 'rod': 'OLD_ROD'}),
    (143, {'method': 'static', 'map': MAPS['ROUTE_12'], 'fragment': 'SNORLAX'}),
    (150, {'method': 'static', 'map': MAPS['CERULEAN_CAVE_B1F'], 'fragment': 'MEWTWO'})],
    ids=['grass', 'repeat', 'surf', 'fish', 'snorlax', 'legendary'])
def test_every_kind_of_hunt_with_no_ball_and_no_money_gives_way(dex, project):
    from pokesim.policies.shopping import ShoppingController
    goal = Goal('collect_hunt' if project['method'] != 'static' else 'collect_static', 'Hunt', 'Hunt')

    def plan(money, balls=()):
        s = state(map=MAPS['ROUTE_1'], money=money, items=((ITEMS['POTION'], 3), *balls))
        return ShoppingController().plan(s, goal, {**project, 'species': sid(dex), 'key': 'hunt'},
                                         requested_goal=goal.key, healing=False, in_league=False, has_pokedex=True,
                                         completed_champion=True, reach=lambda targets: targets[0])
    assert plan(100).abandon
    assert plan(100000).goal.key == 'restock'
    # The Master Ball is a ball the hunt may throw at a legendary.
    if dex == 150:
        assert plan(100, ((ITEMS['MASTER_BALL'], 1),)).goal is goal


@pytest.mark.parametrize('requests', [{'0': 1}, {'152': 1}, {'69': -1}, {'69': True}, []])
def test_invalid_peer_demand_is_rejected(requests):
    participant = object.__new__(Participant)
    participant.emu = SimpleNamespace(policy=SimpleNamespace(collection=Collection()))
    with pytest.raises(ValueError):
        participant.collection_demand({'requests': requests})
