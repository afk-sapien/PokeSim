"""Training and stone evolutions of the request queue in Red, Blue and Yellow, and Don't evolve."""
import json
import random
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from pokecore.gen1 import W_WHICH_POKEMON
from pokesim import champion_shop
from pokesim.pokemon import experience_at_level
from pokesim.planning import queue as q
from pokesim.policies import collection as rules
from pokesim.policies import requests as asking
from pokesim.policies import training
from pokesim.policies.storage import StorageController
from pokesim.policies.strategic import StrategicPolicy
from pokesim.runtime.policy import PolicyContext
from pokesim.runtime.requests import Requests
from pokesim.strategy_data import ITEMS, MAPS, SPECIES
from pokesim.trade.preferences import assign, identity, tagged
from test_gen1_day_care import (COPY, FULL, OTHERS, SEAT, STRONG, boxed, drawn_projects, errands, left, navigator,
                                planner)
from test_gen1_day_care import key as copy_key
from test_gen1_requests import ask, draw, hunt, step
from test_level100_priority import individual, postgame as champion
from red_postgame import PLAN, SPECIES_ID, postgame
from test_screen import fake_mem
from test_strategy import mon

PIDGEY, CLEFAIRY, PIKACHU, KADABRA, EEVEE, MACHOP = 16, 35, 25, 64, 133, 66
TRAINER = 77


def one(number, level=20, nick=None, dvs=(5, 6, 7, 8, 9), **fields):
    sid = SPECIES_ID[number]
    return mon(species=sid, level=level, hp=90, max_hp=90, dvs=dvs, trainer_id=TRAINER, moves=(33, 0, 0, 0),
               experience=experience_at_level(level, SPECIES[sid]['growth']), nick=nick or SPECIES[sid]['name'], **fields)


def world(*party, **fields):
    c, s, nav = postgame()
    s = replace(s, party=(mon(hp=200, max_hp=200, level=90, moves=(33, 15, 0, 0), pp=(35, 30, 0, 0)), *party),
                map=MAPS['CELADON_CITY'], x=20, y=20, hall_of_fame_count=1, money=90000, **fields)
    nav.update_story(s)
    c.tm_moves = {210: 38}
    # A visit would go first, and these tests are about the requests and the bot's own turns.
    c._visits_ready = lambda draw: []
    return c, s, nav


def train(member, level, evolve=True, ident='t'):
    return q.Request(ident, q.TRAIN, {'key': identity(asdict(member)), 'level': level, 'evolve': evolve}, label='Train')


def evolve(member, into, ident='e'):
    return q.Request(ident, q.EVOLVE, {'key': identity(asdict(member)), 'into': into, 'item': 0}, label='Evolve')


def grown(s, index, **fields):
    party = list(s.party)
    party[index] = replace(party[index], **fields)
    return replace(s, party=tuple(party))


def test_a_training_goes_ten_levels_at_a_time_until_the_level_is_met():
    # A copy with one weak move, which the bot's own draw leaves out.
    pidgey = one(PIDGEY, 24)
    c, s, nav = world(pidgey)
    asked = ask(c, train(pidgey, 40))
    draw(c, s, nav)
    assert (c.project['method'], c.project['target_level'], asked.running) == ('train', 30, 't')
    s = grown(s, 1, level=30, species=SPECIES_ID[17], experience=experience_at_level(30, 'MEDIUM_SLOW'))
    step(c, s)
    assert c.project is None and len(asked) == 1
    draw(c, s, nav)
    assert (c.project['target_level'], asked.running) == (40, 't')
    s = grown(s, 1, level=40)
    step(c, s)
    draw(c, s, nav)
    assert not len(asked) and asked.queue.ended[0].how == q.DONE
    assert 'request' not in (c.project or {})


def test_a_training_to_100_is_allowed_and_a_session_that_ran_out_starts_again():
    pidgey = one(PIDGEY, 93)
    c, s, nav = world(pidgey)
    # Victory Road is shut in this world.
    nav.distance_lookup = lambda *args: lambda targets: 10
    asked = ask(c, train(pidgey, 100))
    draw(c, s, nav)
    assert c.project['target_level'] == 100
    key = c.project_key
    c.project['gains'] = {'experience': 900}
    training.session(c.project)['active_frames'] = training.TRAINING_LIMIT
    step(c, s)
    assert c.project is None and not c.director.waiting(key, c.clock)
    draw(c, s, nav)
    assert c.project_key == key and asked.running == 't'


def test_a_twin_is_told_apart_by_its_nickname_and_two_alike_wait():
    named, plain = one(PIDGEY, 20, 'BIRDY'), one(PIDGEY, 20)
    c, s, nav = world(named, plain)
    listed = [asdict(member) for member in s.party]
    assign(listed)
    for index in (1, 2):
        wanted = tagged(listed[index]['trade_key'])
        assert '~' in wanted
        asked = ask(c, replace(train(plain, 30), target={'key': wanted, 'level': 30, 'evolve': True}))
        c.project = None
        draw(c, s, nav)
        assert asked.running == 't' and c.trainee(s, c.project) == index
        c.abandon('Next', stand_down=False)
    asked = ask(c, train(plain, 30))
    draw(c, s, nav)
    assert asked.waits == {'t': asking.TWINS}


def test_a_pokemon_that_left_waits_with_why():
    pidgey = one(PIDGEY)
    c, s, nav = world()
    asked = ask(c, train(pidgey, 30), evolve(one(EEVEE), 134))
    draw(c, s, nav)
    assert asked.waits == {'t': asking.GONE, 'e': asking.GONE}
    c.clock += asking.LOOK_AGAIN
    draw(c, replace(s, daycare=pidgey), nav)
    assert asked.waits['t'] == asking.IN_DAY_CARE


def test_a_stone_evolution_runs_for_that_pokemon_and_ends_once_it_evolved():
    # The held Vaporeon is better, and Eevee still has moves to learn, so the bot itself would not evolve it.
    eevee, better = one(EEVEE, 20), one(134, 60, dvs=(15,) * 5)
    c, s, nav = world(eevee, better, items=((ITEMS['WATER_STONE'], 1), (ITEMS['POKE_BALL'], 10)))
    s = replace(s, owned=frozenset({1, 133, 134}))
    c.eevee_choice = 136
    asked = ask(c, evolve(eevee, 134))
    goal = draw(c, s, nav)
    assert goal.key == 'collect_evolve' and c.trainee(s, c.project) == 1 and asked.running == 'e'
    s = grown(s, 1, species=SPECIES_ID[134], nick='VAPOREON')
    step(c, s)
    draw(c, s, nav)
    assert not len(asked) and asked.queue.ended[0].how == q.DONE


def test_a_stone_is_bought_first_and_a_short_purse_waits():
    eevee = one(EEVEE)
    c, s, nav = world(eevee)
    asked = ask(c, evolve(eevee, 135))
    draw(c, replace(s, money=900), nav)
    assert asked.waits == {'e': 'Needs ₽2,500 for a Thunder Stone'}
    c.clock += asking.LOOK_AGAIN
    goal = draw(c, s, nav)
    assert goal.key == 'collect_stone' and goal.targets[0][0] == MAPS['CELADON_MART_4F']


def test_a_moon_stone_comes_from_the_bag_or_the_open_champion_counter():
    clefairy = one(CLEFAIRY)
    c, s, nav = world(clefairy)
    s = replace(s, owned=s.owned | {36})
    asked = ask(c, evolve(clefairy, 36))
    c.tm_moves = {}
    draw(c, s, nav)
    assert asked.waits == {'e': 'No Moon Stone in the bag and no shop sells one yet'}
    c.tm_moves, c.clock = {210: 38}, c.clock + asking.LOOK_AGAIN
    goal = draw(c, s, nav)
    assert goal.key == 'collect_stone' and goal.targets[0][0] == MAPS['CELADON_MART_2F']
    plan = asking.moon_stone_plan(s, c.project)
    assert plan['item'] == ITEMS['MOON_STONE'] and champion_shop.valid_plan(s, plan, ())
    held = replace(s, items=(*s.items, (ITEMS['MOON_STONE'], 1)))
    assert asking.moon_stone_plan(held, c.project) is None
    assert c.goal(held).key == 'collect_evolve'


def test_the_moon_stone_trip_serves_the_request_under_way():
    clefairy = one(CLEFAIRY)
    c, s, nav = world(clefairy)
    policy = StrategicPolicy(3)
    policy.collection, policy.nav = c, nav
    ask(c, evolve(clefairy, 36))
    goal = draw(c, s, nav)
    result, actions = policy._tm_development(s, goal, False)
    assert result.key == 'buy_tm' and actions is None and policy.tm_plan['item'] == ITEMS['MOON_STONE']


def evolving(*lines):
    return fake_mem({14: 'What? NIDOKING', 16: 'is evolving!'} if not lines else dict(lines))


def presses(policy, s, mem):
    policy.observed_map = s.map
    return policy.step(PolicyContext(s, 0, mem))[0].button


def test_b_stops_the_evolution_of_exactly_the_pokemon_that_must_not_evolve():
    kept, free = one(PIDGEY, 18), one(PIDGEY, 18, dvs=(1, 2, 3, 4, 5))
    c, s, nav = world(kept, free)
    policy = StrategicPolicy(3)
    policy.requests = Requests()
    policy.requests.edit({'op': 'add', 'request': hunt('first').to_dict()})
    policy.requests.edit({'op': 'add', 'request': train(kept, 50, evolve=False).to_dict()})
    # Another project or none runs, and the request only waits.
    battle = replace(s, in_battle=1, textbox=True)
    for slot, button in ((1, 'b'), (2, 'a')):
        mem = evolving()
        mem[W_WHICH_POKEMON] = slot
        assert presses(policy, battle, mem) == button
    mem = evolving((14, 'PIDGEY grew to'), (16, 'level 18!'))
    mem[W_WHICH_POKEMON] = 1
    assert presses(policy, battle, mem) == 'a'
    policy.requests.edit({'op': 'cancel', 'id': 't'})
    mem = evolving()
    mem[W_WHICH_POKEMON] = 1
    assert presses(policy, battle, mem) == 'a'


@pytest.mark.parametrize(('others', 'missing', 'button'), [
    ((), False, 'b'), (({},), False, 'a'), ((), True, 'a'), (({'level': 99},), False, 'a')])
def test_b_stops_the_evolution_of_the_one_its_species_needs(others, missing, button):
    """It evolves with another one at home, or for a missing entry."""
    trained = one(PIDGEY, 18)
    _, s, _ = world(trained, *(one(PIDGEY, **{'level': 5, 'dvs': (1, 2, 3, 4, 5), **other}) for other in others))
    s = replace(s, owned=frozenset(s.owned) - {17} if missing else frozenset(s.owned) | {17}, in_battle=1, textbox=True)
    mem = evolving()
    mem[W_WHICH_POKEMON] = 1
    assert presses(StrategicPolicy(3), s, mem) == button


def test_a_rare_candy_never_evolves_the_one_its_species_needs():
    _, s, _ = world(one(PIDGEY, 17))
    s = replace(s, owned=frozenset(s.owned) | {17})
    assert StrategicPolicy(3).kept_forms(s) == {1}
    assert StrategicPolicy(3).kept_forms(grown(s, 1, level=12)) == frozenset()


def test_the_kept_answer_about_an_evolution_follows_the_boxes():
    """The PC is rated once while nothing changes, and again when the other copy arrives or leaves."""
    _, alone, _ = world(one(PIDGEY, 17))
    _, two, _ = world(one(PIDGEY, 17), one(PIDGEY, 5, dvs=(1, 2, 3, 4, 5)))
    policy, asked = StrategicPolicy(3), []
    rate = policy.pc_rated
    policy.pc_rated = lambda s: asked.append(s) or rate(s)
    for s, kept in ((alone, {1}), (alone, {1}), (two, frozenset()), (two, frozenset()), (alone, {1})):
        assert policy.kept_forms(replace(s, owned=frozenset(s.owned) | {17})) == kept
    assert len(asked) == 3
    # A person orders the other copy released, then takes it back.
    orders = {identity(asdict(two.party[2])): 'release'}
    for ordered, kept in (({}, frozenset()), (orders, {1}), ({}, frozenset())):
        policy.release_requests = lambda ordered=ordered: ordered
        assert policy.kept_forms(replace(two, owned=frozenset(two.owned) | {17})) == kept


def test_a_request_that_lets_it_evolve_presses_no_b():
    pidgey = one(PIDGEY, 18)
    _, s, _ = world(pidgey)
    policy = StrategicPolicy(3)
    policy.requests = Requests()
    policy.requests.edit({'op': 'add', 'request': train(pidgey, 50).to_dict()})
    mem = evolving()
    mem[W_WHICH_POKEMON] = 1
    assert presses(policy, replace(s, in_battle=1, textbox=True), mem) == 'a'


def test_no_rare_candy_stone_or_evolution_goal_of_the_bot_touches_it():
    # Rare Candy forces the evolution, so B cannot stop it.
    kept = one(PIDGEY, 35)
    _, s, _ = world(kept)
    s = grown(s, 0, level=100)
    candy = ITEMS['RARE_CANDY']
    assert champion_shop.recipient(s, candy) == 1
    assert champion_shop.recipient(s, candy, kept={1}) is None
    policy = StrategicPolicy(3)
    policy.tm_moves = {210: 38}
    policy.requests = Requests()
    policy.requests.edit({'op': 'add', 'request': train(kept, 50, evolve=False).to_dict()})
    bag = replace(s, items=((candy, 5),))
    assert policy.kept_forms(bag) == {1}
    supplies, _, _ = policy._tm_options(bag, frozenset())
    assert supplies == []
    full = replace(s, items=tuple((item, 1) for item in range(100, 118)) + ((candy, 5),))
    policy._use_item = lambda *args, **kwargs: pytest.fail('used on a Pokémon that must not evolve')
    assert policy._spend_vitamins(full) is None

    eevee = one(EEVEE, 60)
    c, s, nav = world(eevee, items=((ITEMS['WATER_STONE'], 1),))
    c.eevee_choice = 134

    def evolutions():
        return [p for p in c.offers(s, nav, __import__('random').Random(3))[1].values() if p['method'] == 'evolve']
    assert evolutions()
    ask(c, train(eevee, 100, evolve=False))
    assert not evolutions()


def test_a_copy_in_the_queue_never_goes_to_the_day_care():
    s = boxed(champion(party=(STRONG,)), COPY)
    assert errands(s)
    asked = Requests()
    asked.edit({'op': 'add', 'request': {**train(COPY, 100).to_dict(), 'target': {
        'key': copy_key(COPY), 'level': 100, 'evolve': True}}})
    assert errands(s, requests=lambda: asked) == []


def own_project(c, s, nav, member, method):
    """Start the bot's own project ``method`` for ``member``, as its draw offers it."""
    wanted = identity(asdict(member))
    found = next(p for p in c.offers(s, nav, random.Random(3))[1].values()
                 if p['method'] == method and p.get('trainee_key') == wanted)
    c._start(s, nav, found, None, None)
    return c.project


def eevee_world():
    eevee = one(EEVEE, 60)
    c, s, nav = world(eevee, items=((ITEMS['WATER_STONE'], 1), (ITEMS['POKE_BALL'], 10)))
    c.eevee_choice = 134
    # No money for the Thunder Stone, so the request waits.
    return eevee, c, replace(s, money=100), nav


def held_back(c, s, nav):
    """Whether no project of the bot works with a queued Pokémon after a few plans."""
    for seed in range(3):
        step(c, s)
        c.choose(s, nav, random.Random(seed), PLAN)
        for own in (c.project, (c.paused or {}).get('project')):
            if own and own['method'] in ('train', 'evolve') and any(map(c.asked_for, c.partner_matches(s, own))):
                return False
    return True


def test_the_bots_own_stone_never_works_on_a_pokemon_whose_request_waits():
    eevee, c, s, nav = eevee_world()
    own_project(c, s, nav, eevee, 'evolve')
    asked = ask(c, evolve(eevee, 135))
    assert held_back(c, s, nav)
    assert asked.waits == {'e': 'Needs ₽2,500 for a Thunder Stone'}


def test_a_project_set_aside_is_not_given_back_once_its_pokemon_is_queued():
    eevee, c, s, nav = eevee_world()
    own_project(c, s, nav, eevee, 'evolve')
    asked = ask(c, hunt())
    step(c, s)
    draw(c, s, nav)
    assert asked.running == 'h' and c.paused['project']['method'] == 'evolve'
    asked.edit({'op': 'add', 'request': train(eevee, 100, evolve=False).to_dict()})
    asked.edit({'op': 'add', 'request': evolve(eevee, 135).to_dict()})
    # The training cannot run here, so nothing of the queue does once the hunt is gone.
    nav.distance_lookup = lambda *args: lambda targets: None
    asked.edit({'op': 'cancel', 'id': 'h'})
    assert held_back(c, s, nav) and c.paused is None
    assert asked.running is None and set(asked.waits) == {'t', 'e'}


@pytest.mark.parametrize('stone, first, other', [('MOON_STONE', (CLEFAIRY, 36), 39), ('FIRE_STONE', (37, 38), 58)])
def test_the_stone_a_request_waits_for_works_on_no_other_pokemon(stone, first, other):
    asker = one(first[0])
    c, s, nav = world(asker, one(other))

    def parents(count):
        held = replace(s, items=((ITEMS[stone], count), (ITEMS['POKE_BALL'], 10)))
        return {SPECIES[p['parent']]['dex'] for p in c.offers(held, nav, random.Random(3))[1].values() if p['method'] == 'evolve'}
    assert other in parents(1)
    ask(c, replace(evolve(asker, first[1]), target={**evolve(asker, first[1]).target, 'item': ITEMS[stone]}))
    assert other not in parents(1) and other in parents(2)


def test_the_pokemon_of_the_work_set_aside_keeps_its_plan_role_while_a_request_runs():
    eevee, c, s, nav = eevee_world()
    key = own_project(c, s, nav, eevee, 'evolve')['trainee_key']
    assert key in StorageController.plan_inputs(c.project, c, s)[1]
    asked = ask(c, hunt())
    step(c, s)
    draw(c, s, nav)
    assert asked.running == 'h' and c.paused['project']['trainee_key'] == key
    assert key in StorageController.plan_inputs(c.project, c, s)[1]
    c.paused = None
    assert key not in StorageController.plan_inputs(c.project, c, s)[1]


def test_a_save_made_before_the_request_does_not_bring_the_project_back():
    eevee, c, s, nav = eevee_world()
    own_project(c, s, nav, eevee, 'evolve')
    running = json.loads(json.dumps(c.state_dict()))
    c.pause('A request goes first')
    aside = json.loads(json.dumps(c.state_dict()))
    for saved in (running, aside):
        ask(c, evolve(eevee, 135))
        c.load(saved)
        assert c.project or c.paused
        assert held_back(c, s, nav)


def test_the_bots_own_training_of_a_queued_pokemon_neither_goes_on_nor_starts():
    trainee = individual(60, 3)
    s = champion(party=(trainee,))
    c, nav = planner(s), navigator()
    own_project(c, s, nav, trainee, 'train')
    # It has no such evolution, so the request waits.
    asked = ask(c, evolve(trainee, 134))
    assert held_back(c, s, nav) and set(asked.waits) == {'e'}
    asked.edit({'op': 'cancel', 'id': 'e'})
    own_project(c, s, nav, trainee, 'train')


def test_a_project_for_another_copy_of_the_species_goes_on():
    first, second = one(EEVEE, 60), one(EEVEE, 40, dvs=(1, 2, 3, 4, 5))
    c, s, nav = world(first, second, items=((ITEMS['WATER_STONE'], 1), (ITEMS['POKE_BALL'], 10)))
    c.eevee_choice, s = 134, replace(s, money=100)
    own = own_project(c, s, nav, first, 'evolve')
    ask(c, evolve(second, 135))
    step(c, s)
    draw(c, s, nav)
    assert c.project is own and c.trainee(s, own) == 1


def test_a_stone_on_its_way_is_put_back_when_its_pokemon_is_queued():
    eevee, c, s, nav = eevee_world()
    policy = StrategicPolicy(3)
    policy.collection, policy.nav = c, nav
    c.requests = lambda: policy.requests
    own_project(c, s, nav, eevee, 'evolve')
    policy.shortcut.machine = SimpleNamespace(kind='use_item')
    policy.requests = Requests()
    policy._observe(s, 'overworld', None)
    assert policy.shortcut.active
    policy.requests.edit({'op': 'add', 'request': evolve(eevee, 135).to_dict()})
    policy._observe(s, 'overworld', None)
    assert c.project is None and not policy.shortcut.active


def day_care_errand(c, s):
    nav = navigator()
    [errand] = [p for p in drawn_projects(c, s) if p['method'] == 'day_care']
    c._start(s, nav, errand, None, None)
    return nav


def queued_copy(level=100):
    asked = Requests()
    asked.edit({'op': 'add', 'request': {**train(COPY, level).to_dict(), 'target': {
        'key': copy_key(COPY), 'level': level, 'evolve': True}}})
    # It is stuck, so the request waits.
    return asked


def test_a_day_care_errand_under_way_only_brings_the_lent_seat_home(monkeypatch):
    monkeypatch.setitem(asking.OFFERS, q.TRAIN, lambda *args: asking.NOT_NOW)
    start = boxed(champion(party=FULL), COPY)
    c = planner(start)
    nav = day_care_errand(c, start)
    carried = boxed(replace(start, party=(STRONG, *OTHERS, COPY)), SEAT)
    asked = queued_copy()
    c.requests = lambda: asked
    step(c, carried)
    goal = draw(c, carried, nav)
    assert c.project.get('return_leg') and goal.key == 'party_collection'
    assert c.day_care_move(carried, c.project)[0] == 'deposit'
    leg = c.project
    step(c, carried)
    assert c.project is leg
    # With the seat home nothing is left of the errand.
    home = boxed(replace(start, party=FULL), COPY)
    step(c, home)
    draw(c, home, nav)
    assert c.day_care_errand is None and (c.project or {}).get('method') != 'day_care'


def test_a_queued_pokemon_the_day_care_raised_still_comes_out(monkeypatch):
    monkeypatch.setitem(asking.OFFERS, q.TRAIN, lambda *args: asking.IN_DAY_CARE)
    inside = champion(party=(STRONG,), daycare=left(COPY, 100), daycare_fee=100)
    c = planner(inside)
    day_care_errand(c, inside)
    own, asked = c.project, queued_copy()
    c.requests = lambda: asked
    step(c, inside)
    assert c.project is own and c.day_care_move(inside, own) == ('take', None)


def test_the_queue_shows_the_level_the_bot_last_saw_while_the_request_runs_or_waits():
    pidgey, eevee = one(PIDGEY, 24), one(EEVEE, 31)
    c, s, nav = world(pidgey, eevee)
    asked = ask(c, train(pidgey, 40), evolve(eevee, 135))

    def levels():
        return [request.level for request in asked]
    c.completed_champion = False
    c.follow_requests(s, True)
    assert levels() == [24, 31]
    c.completed_champion = True
    step(c, s)
    draw(c, s, nav)
    assert asked.running == 't'
    s = grown(s, 1, level=25)
    step(c, s)
    assert levels() == [25, 31]
    # The one that waits is looked at again now and then.
    s = grown(s, 2, level=32)
    c.clock += asking.LOOK_AGAIN
    step(c, s)
    assert levels() == [25, 32]


def test_each_reason_reads_well_after_waiting():
    c, s, nav = world()
    asked = ask(c, train(one(PIDGEY), 30), hunt('any', 150), hunt('here', 19, place='grass:9999'),
                hunt('shiny', 16, success=q.SHINY))
    draw(c, replace(s, map=MAPS['ROUTE_1'], x=5, y=5), nav)
    assert asked.waits == {'t': 'It is not in the party or the PC', 'any': 'No longer found in the wild',
                           'here': 'No longer found there',
                           'shiny': 'Fair wild DVs is off, so no wild Pokémon here is shiny or perfect'}
    assert asking.IN_DAY_CARE == 'It is at the Day Care'


def test_the_train_options_list_the_levels_above_it():
    machop, old = one(MACHOP, 37), one(PIDGEY, 100)
    c, s, nav = world(machop, old)
    key = {'key': identity(asdict(machop)), 'box': None, 'position': 2}
    options = c.request_options(s, nav, q.TRAIN, key)
    assert (options['offered'], options['why'], options['level'], options['evolves']) == (True, None, 37, False) or \
        options['evolves']
    assert options['levels'] == [40, 50, 60, 70, 80, 90, 100]
    frames = [options['frames'][str(level)] for level in options['levels']]
    assert frames == sorted(frames) and frames[0] > 0
    done = c.request_options(s, nav, q.TRAIN, {'key': identity(asdict(old)), 'box': None, 'position': 3})
    assert not done['offered']


def test_the_evolve_options_list_the_stones_and_point_to_trading():
    eevee, kadabra, plain = one(EEVEE), one(KADABRA), one(PIDGEY)
    c, s, nav = world(eevee, kadabra, plain)

    def options(member, at=None):
        return c.request_options(at or s, nav, q.EVOLVE, {'key': identity(asdict(member)), 'box': None, 'position': 1})
    found = options(eevee)
    assert found['offered'] and {row['into'] for row in found['choices']} == {134, 135, 136}
    assert all(row['why'] is None and row['frames'] > 0 for row in found['choices'])
    poor = options(eevee, replace(s, money=10))
    assert all(row['why'].startswith('Needs ₽2,500 for a ') for row in poor['choices'])
    assert options(kadabra)['trade'] == ['Alakazam'] and options(kadabra)['choices'] == []
    assert not options(plain)['offered']


def test_yellows_pikachu_is_never_offered_a_stone(monkeypatch):
    pikachu = one(PIKACHU)
    c, s, nav = world(pikachu)
    target = {'key': identity(asdict(pikachu)), 'box': None, 'position': 1}
    assert c.request_options(s, nav, q.EVOLVE, target)['offered']
    monkeypatch.setattr(rules, 'REFUSES_EVOLUTION', {PIKACHU})
    assert not c.request_options(s, nav, q.EVOLVE, target)['offered']


def test_two_alike_are_listed_with_why_they_cannot_be_asked_for():
    first, second = one(EEVEE, 20), one(EEVEE, 30)
    c, s, nav = world(first, second)
    for kind in (q.TRAIN, q.EVOLVE):
        options = c.request_options(s, nav, kind, {'key': identity(asdict(first)), 'box': None, 'position': 1})
        assert options['offered'] and options['why'] == asking.TWINS and options['name'] == 'Eevee'
