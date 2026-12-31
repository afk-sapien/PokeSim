"""A finished Red, Blue or Yellow run visits a place for the sight of it now and then (planning/sights.py)."""
import json
import random
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.planning import sights as places
from pokesim.planning.goals import Abandon
from pokesim.planning.sights import DAY, LIMIT, LOOK, PICTURE, SETTLE, Sight, Stop
from pokesim.policies import jobs, kinds, sights
from pokesim.policies.collection import CENTERS, MAPS, VISIT_LOOK, Collection
from pokesim.policies.progression import BAG_SLOTS
from pokesim.runtime.preparation import overworld_ready
from pokesim.state import journal
from pokesim.strategy_data import ITEMS
from test_gen1_requests import ask, hunt as request
from test_rotation_gen1 import COMMON, PLAN, TAUROS, anywhere, done, sid
from test_strategy import flags

DIPLOMA = Sight('diploma', 'Fetching it', 'Got it', (Stop('A'),), shows='DIPLOMA', milestone=True, first=True)
OAK = Sight('oak', 'Asking', 'Asked', (Stop('B'),), first=True)
HOME = Sight('home', 'Going home', 'Was home', (Stop('C'),))
ZOO = Sight('zoo', 'Looking', 'Looked', (Stop('D'), Stop('E')))
ROWS = (HOME, DIPLOMA, OAK, ZOO)


def keys(kept, clock):
    return [row.key for row in places.due(ROWS, kept, clock)]


def test_the_diploma_and_oak_come_at_once_and_the_rest_one_a_day_the_longest_unseen_first():
    kept, clock = {}, 5 * DAY
    assert keys(kept, clock) == ['diploma', 'oak', 'home', 'zoo']
    kept = places.note(places.note(kept, DIPLOMA, clock), DIPLOMA, clock, counted=True)
    assert keys(kept, clock + 1) == ['oak']
    kept = places.note(kept, OAK, clock + 1, counted=True)
    assert keys(kept, clock + 2) == []
    assert keys(kept, clock + 1 + DAY) == ['home', 'zoo']
    kept = places.note(kept, HOME, clock + 1 + DAY, counted=True)
    assert keys(kept, clock + 1 + 2 * DAY) == ['zoo']
    kept = places.note(kept, ZOO, clock + 1 + 2 * DAY, counted=True)
    # Oak is the longest unseen now, and the diploma never comes again.
    assert keys(kept, clock + 1 + 9 * DAY) == ['oak', 'home', 'zoo']


def test_a_visit_that_showed_nothing_rests_like_any_other_and_a_milestone_is_tried_again():
    kept = places.note({}, DIPLOMA, 0)
    assert 'diploma' not in keys(kept, DIPLOMA.rest * DAY - 1)
    assert keys(kept, DIPLOMA.rest * DAY)[0] == 'oak'
    assert 'diploma' in keys(kept, DIPLOMA.rest * DAY)


def test_the_best_moment_stays_on_the_screen_and_its_picture_is_taken_once():
    run = {'stop': 0, 'opened': True}
    assert places.follow(DIPLOMA, run, 0, 'CONGRATULATIONS!') == 'answer'
    assert [places.follow(DIPLOMA, run, clock, 'DIPLOMA') for clock in (10, 10 + PICTURE, 11 + PICTURE)] == [
        'wait', 'picture', 'wait']
    assert places.follow(DIPLOMA, run, 10 + LOOK, 'DIPLOMA') == 'answer'
    assert places.follow(DIPLOMA, run, 500, None) == 'wait' and run['stop'] == 0
    places.follow(DIPLOMA, run, 500 + SETTLE, None)
    assert run['stop'] == 1 and 'opened' not in run


def test_a_row_with_pages_turns_that_many_and_leaves_with_b():
    row = Sight('teams', 'Looking', 'Looked', (Stop('PC', answer=3),), shows='TEAM', pages=2)
    run, taken = {'stop': 0, 'opened': True}, []
    assert places.follow(row, run, 0, 'LOG OFF') == 'answer'
    for clock in range(1, 4 * LOOK, 10):
        taken.append(places.follow(row, run, clock, 'TEAM 1'))
    assert [press for press in taken if press != 'wait'][:3] == ['picture', 'a', 'a'] and taken[-1] == 'b'
    assert places.follow(row, run, 5 * LOOK, 'LOG OFF') == 'b'


def test_a_flag_and_not_a_text_tells_whether_a_visit_with_one_counted():
    gift = Sight('gift', 'Going', 'Got one', (Stop('A'),), flag='EVENT_GOT_TM29')
    run = {'since': 0, 'stop': 1, 'told': True}
    assert places.finished(gift, run, 1, True) is True
    assert places.finished(gift, run, 1, False) == Abandon('There was nothing to see')


@pytest.mark.parametrize('row', sights.ROWS, ids=lambda row: row.key)
def test_every_row_names_a_place_to_stand_and_plain_words(row):
    s = SimpleNamespace(map=1, x=2, y=3)
    for stop in row.stops:
        goal = sights.goal(s, row, stop, CENTERS)
        buys = row.lost and stop == row.stops[0]
        assert goal.targets and goal.key == ('collect_coins' if buys else 'collect_sight') and goal.title == row.title
        assert stop.map == sights.PIKACHU or goal.facing
    assert not any(word in (row.title + row.told + row.lost).lower() for word in ('outing', 'sight'))
    assert row.room == bool(row.flag)


def finished():
    c, snapshot, _ = done()
    c.clock = 10 * DAY
    return c, snapshot, anywhere()


def picked(c, snapshot, nav):
    return c.pick(snapshot, nav, random.Random(0), PLAN)


def test_a_finished_run_fetches_the_diploma_first_and_sets_its_turn_aside():
    c, snapshot, nav = finished()
    c.project = {'method': 'train', 'parent': sid(128), 'target_level': 100, 'key': 'train', 'initial_level': 90}
    goal, _, start = picked(c, snapshot, nav)
    assert goal.title == 'Fetching the diploma for a finished Pokédex'
    assert c.sights == {} and c.project['method'] == 'train'
    start()
    assert c.project_key == 'sight:diploma' and c.paused['project']['method'] == 'train'
    assert c.sights == {'diploma': [c.clock, 0]}
    # The Queue page goes on naming the turn, and no list of coming turns holds the visit.
    policy = SimpleNamespace(collection=c, requests=None)
    assert jobs.now(policy, snapshot).job.kind == 'train'


def left_over(level=100):
    """A run with no work left whose places and race all rest, and what it draws then."""
    c, snapshot, _ = done(balls=0, party=(replace(COMMON, level=level), replace(COMMON, level=30, trainer_id=2, moves=(45, 0, 0, 0))))
    c.clock, nav, snapshot = 10 * DAY, anywhere(), replace(snapshot, saffron_open=True)
    c.director.completed.update(train=4)
    nav.can_cut = True
    # Every place was seen today and the race was run six hours ago, so all of them rest.
    c.sights = {row.key: [c.clock - 100 - place, 1] for place, row in enumerate(sights.ROWS)}
    # One place has had no way there for days, which must not keep the race waiting.
    c.sights['oak'] = [1, 1]
    c.next_marathon = c.clock + 1

    c._draw_training = lambda *args: None
    return c, snapshot, nav, lambda: [option.key for option in c.offers(snapshot, nav, random.Random(0))[0]]


def test_with_no_work_left_visits_and_marathons_take_turns_and_a_finished_team_never_meets_the_league():
    c, snapshot, nav, drawn = left_over()
    kinds_had = []
    for _ in range(6):
        goal, _, start = picked(c, snapshot, nav)
        start()
        kinds_had.append(c.project['method'])
        c.project = None
        c.clock += 60
    assert kinds_had == ['marathon', 'sight'] * 3
    assert not any('rematch' in key for key in drawn())


def test_with_no_work_left_the_league_runs_only_to_train_the_one_that_leads_and_once_a_day_also_after_a_reload():
    c, snapshot, nav, drawn = left_over(level=99)
    before = json.loads(json.dumps(c.state_dict()))
    goal, _, start = picked(c, snapshot, nav)
    start()
    assert c.project['method'] == 'rematch' and 'money' not in goal.reason
    c.load(before)
    c.project, c.idle_token = None, None
    assert not any('rematch' in key for key in drawn())
    c.clock += DAY
    c.next_marathon = c.clock + 1
    assert 'rematch' in drawn()[0]


def test_a_trade_that_can_run_goes_before_visits_marathons_and_the_league():
    c, snapshot, nav, drawn = left_over(level=99)
    trade = {'method': 'trade', 'species': sid(124), 'give': sid(61), 'map': MAPS['ROUTE_1'], 'key': 'trade'}
    c._weigh = lambda draw, lent, waiting: ([SimpleNamespace(key='trade')], {'trade': trade}, draw.travel, draw.labels)
    assert drawn() == ['trade']
    # A trade with another game takes the bot over between any two steps outside the League.
    assert overworld_ready(SimpleNamespace(valid=True, started=True, in_battle=0, map=snapshot.map, textbox=False, start_menu=False), 'overworld')


def test_a_visit_ends_when_it_was_seen_and_the_turn_goes_on():
    c, snapshot, nav = finished()
    picked(c, snapshot, nav)[2]()
    c.project.update(stop=1, told=True)
    c.observe(snapshot)
    assert c.project is None and c.sights['diploma'][1] == 1 and c.history[-1].startswith('Completed: Fetching the diploma')


@pytest.mark.parametrize('change, reason', [({'stop': 1}, 'There was nothing to see'), ({}, 'The visit took too long')])
def test_a_visit_with_nothing_to_see_or_past_its_limit_is_given_up_and_rests(change, reason):
    c, snapshot, nav = finished()
    picked(c, snapshot, nav)[2]()
    c.project.update(change)
    c.clock += 0 if change else LIMIT
    assert c.project.rules.finished(kinds.View(c, snapshot), c.project) == Abandon(reason)
    c.observe(snapshot)
    assert c.project is None and c.sights['diploma'][1] == 0
    c.clock += VISIT_LOOK
    assert c._pick_sight(snapshot, nav)[0].title == 'Showing Professor Oak the finished Pokédex'


@pytest.mark.parametrize('project', [
    {'method': 'marathon', 'key': 'marathon', 'checkpoint': 1},
    {'method': 'rematch', 'key': 'rematch'},
    {'method': 'safari_visit', 'key': 'safari', 'map': MAPS['SAFARI_ZONE_EAST'], 'entered': True},
    {'method': 'grass', 'species': sid(128), 'map': 12, 'key': 'asked', 'request': 'a'},
    {'method': 'gift', 'species': sid(133), 'map': 128, 'fragment': 'EEVEE_POKEBALL', 'key': 'eevee'},
], ids=lambda project: project['key'])
def test_no_visit_cuts_into_a_race_a_league_run_a_paid_entry_a_request_or_another_visit(project):
    c, snapshot, nav = finished()
    c.project = project
    assert c._pick_sight(snapshot, nav) is None


@pytest.mark.parametrize('project', [
    None, {'method': 'safari', 'species': sid(128), 'map': MAPS['SAFARI_ZONE_WEST'], 'key': 'safari:tauros'}])
def test_no_visit_leaves_the_safari_zone_whatever_the_bot_does_there(project):
    c, snapshot, nav = finished()
    c.project = project
    inside = replace(snapshot, event_flags=flags('EVENT_GOT_POKEDEX', 'EVENT_IN_SAFARI_ZONE'))
    assert c._pick_sight(inside, nav) is None
    c.look_for_sight = 0
    assert c._pick_sight(snapshot, nav)


def test_no_visit_starts_in_a_battle_or_before_a_persons_request():
    c, snapshot, nav = finished()
    assert c._pick_sight(replace(snapshot, in_battle=1), nav) is None
    snapshot = replace(snapshot, party=(TAUROS,), stored_pokemon=())
    asked = ask(c, request('a', 128))
    goal, _, start = picked(c, snapshot, nav)
    start()
    assert c.project.get('request') == 'a' and asked.running == 'a' and c.sights == {}


def test_a_place_with_no_way_or_a_need_not_met_is_left_out(monkeypatch):
    c, snapshot, nav = finished()
    monkeypatch.setattr(sights, 'ROWS', (sights.BY_KEY['museum'],))
    assert c._pick_sight(replace(snapshot, money=49), nav) is None
    c.look_for_sight = 0
    nav.distance_lookup.return_value = lambda targets: None
    assert c._pick_sight(snapshot, nav) is None and c.sights == {}
    psychic = sights.BY_KEY['psychic']
    snapshot = replace(snapshot, event_flags=flags('EVENT_GOT_POKEDEX'))
    assert sights.ready(snapshot, psychic)
    assert not sights.ready(replace(snapshot, items=((ITEMS['POTION'], 1),) * BAG_SLOTS), psychic)
    assert not sights.ready(replace(snapshot, event_flags=flags('EVENT_GOT_TM29')), psychic)
    assert not sights.ready(replace(snapshot, owned=frozenset(range(1, 150))), sights.BY_KEY['diploma'])


def test_the_places_seen_survive_a_save_and_an_older_save_has_none():
    c, snapshot, nav = finished()
    picked(c, snapshot, nav)[2]()
    saved = json.loads(json.dumps(c.state_dict()))
    loaded = Collection()
    loaded.load(saved)
    assert loaded.sights == {'diploma': [10 * DAY, 0]} and loaded.project == c.project
    del saved['sights']
    loaded.load(saved)
    assert loaded.sights == {}


def test_the_diploma_is_a_milestone_and_any_other_visit_a_small_entry():
    from pokesim.events import Event
    from pokesim.store import MILESTONE_PRIORITY
    entries = {row.key: Event(**places.entry(row, {row.key: [0, 0]})) for row in sights.ROWS}
    assert all(entry.notable for entry in entries.values())
    assert [key for key, entry in entries.items() if entry.priority >= MILESTONE_PRIORITY] == ['diploma']


def test_a_place_seen_before_is_only_on_the_full_journal(tmp_path):
    from pokesim.events import MINIMAL, Event
    from pokesim.store import Store
    first, again = (Event(**places.entry(HOME, {'home': [0, counted]})) for counted in (0, 1))
    assert again.priority == MINIMAL and not again.notable and again.title == first.title
    store = Store(tmp_path)
    snapshot = SimpleNamespace(map_name='Pallet Town', playtime=(1, 0, 0))
    with store.transaction():
        for event in (first, again, again):
            journal.add(store.db, 1, event.type, event.title, event.body, int(event.notable), event.priority,
                        snapshot.map_name)
    assert len(store.events(notable_only=True)) == 1 and len(store.events()) == 3


def test_a_visit_tells_the_journal_whether_its_place_was_seen_before():
    c, snapshot, nav = finished()
    row = sights.BY_KEY['museum']
    policy = SimpleNamespace(collection=c, clock=PICTURE, reason='')
    for counted, priority in ((0, 2), (1, 1)):
        c.sights = {row.key: [0, counted]}
        c.project = {**places.offer(row, 0), 'stop': len(row.stops) - 1, 'opened': True, 'seen': 0}
        sights.look(policy, row, row.stops[-1], 'A FOSSIL', None, 'dialogue')
        assert c.activity_events.pop()['priority'] == priority


SLOTS = Sight('slots', 'Playing', 'Won a spin', (Stop('COUNTER'), Stop('FIRST'), Stop('NEXT')), lost='Lost every spin')
RED = ('NOT THIS TIME!', 'LINED UP! SCORED 8 COINS!', 'ONE MORE GO? YES NO')
GOLD = ('DARN!', 'LINED UP! WON 8 COINS!', 'PLAY AGAIN? YES NO')


def played(coins, wins=(), words=RED, frames=30, broken=False):
    """(the run, the presses that were no plain A or B, the coins left) of a visit to a machine of either generation. The
    spins in ``wins`` pay eight coins, and each press takes ``frames``."""
    lost, won, again = words
    run, clock, told, spins = {'stop': 1, 'opened': True}, 0, [], 0
    text = 'OUT OF ORDER THIS IS BROKEN.' if broken else 'BET HOW MANY COINS?'
    while run.get('opened'):
        press = places.follow(SLOTS, run, clock, text, coins)
        clock += frames
        if press in ('picture', 'lost'):
            told.append((press, spins))
        elif text == 'BET HOW MANY COINS?':
            text = 'NOT ENOUGH COINS!' if press == 'a' and coins < 3 else 'START! 0' if press == 'a' else None
            if text == 'START! 0':
                coins, spins = coins - 3, spins + 1
        elif text and text.startswith('START!'):
            assert press == 'a'
            turned = int(text[-1]) + 1
            text = f'START! {turned}' if turned < 3 else won if spins in wins else lost
        elif text in (won, lost):
            # The Coin Case holds 9,999, and what is won above that is gone.
            coins, text = min(9999, coins + 8 * (text == won)), again if coins or text == won else 'RAN OUT OF COINS!'
        elif text == again:
            text = {'yes': 'BET HOW MANY COINS?', 'no': None}[press]
        elif text:
            text = None if press in ('a', 'b') else text
        assert clock < LIMIT
    return run, told, coins


@pytest.mark.parametrize('words', [RED, GOLD])
def test_a_visit_to_the_slot_machines_ends_after_20_spins_and_costs_60_coins_at_most(words):
    run, told, coins = played(500, words=words)
    assert run['spins'] == 20 and coins == 440 and told == [('lost', 20)]
    assert run['stop'] == len(SLOTS.stops) and places.finished(SLOTS, {'since': 0, **run}, 1, False) is True
    run, told, coins = played(500, wins=(3, 9), words=words)
    assert run['spins'] == 20 and coins == 456 and told == [('picture', 3)]


def test_a_visit_to_the_slot_machines_ends_after_five_game_minutes_and_with_too_few_coins():
    run, told, _ = played(500, frames=600)
    assert 3 <= run['spins'] < 6 and told == [('lost', run['spins'])]
    assert played(9)[0]['spins'] == 3 and played(11)[2] == 2


def test_a_win_with_a_full_coin_case_goes_on():
    run, told, coins = played(9999, wins=(1, 2))
    assert run['spins'] == 20 and told == [('picture', 1)] and coins == 9999 - 18 * 3


def test_a_machine_out_of_order_is_left_for_the_next_and_the_last_one_ends_the_visit():
    run, told, coins = played(500, broken=True)
    assert run['stop'] == 2 and not run.get('spins') and not told and coins == 500
    assert places.finished(SLOTS, {'since': 0, 'stop': 3}, 1, False) == Abandon('There was nothing to see')


@pytest.mark.parametrize('money, coins, is_open', [
    (0, 9, True), (999999, 8, True), (20000, 0, True), (19999, 8, False)])
def test_the_slot_machines_need_coins_or_money_to_spare(money, coins, is_open):
    _, snapshot, _ = finished()
    snapshot = replace(snapshot, money=money, coins=coins, items=(*snapshot.items, (ITEMS['COIN_CASE'], 1)))
    row = sights.BY_KEY['slots']
    assert sights.ready(snapshot, row) == is_open
    assert not sights.ready(replace(snapshot, items=()), row)
    assert not sights.ready(replace(snapshot, owned=snapshot.owned - {137}), row)


def test_coins_are_not_bought_with_money_that_is_spoken_for(monkeypatch):
    from pokesim.policies import ledger
    _, snapshot, _ = finished()
    snapshot = replace(snapshot, money=30000, coins=0, items=(*snapshot.items, (ITEMS['COIN_CASE'], 1)))
    for spoken, is_open in ((29000, True), (29001, False)):
        monkeypatch.setattr(ledger, 'funds_needed', lambda s, spoken=spoken: spoken)
        assert sights.ready(snapshot, sights.BY_KEY['slots']) == is_open


def test_the_counter_comes_before_the_machine_only_without_coins_and_not_once_the_money_is_gone():
    c, snapshot, nav = finished()
    c.sights = {row.key: [c.clock - DAY, 1] for row in sights.ROWS if row.key != 'slots'}
    snapshot = replace(snapshot, money=30000, coins=0, items=(*snapshot.items, (ITEMS['COIN_CASE'], 1)))
    goal, _, start = picked(c, snapshot, nav)
    start()
    assert (goal.key, goal.targets) == ('collect_coins', ((MAPS['GAME_CORNER'], 5, 8),))
    c.observe(replace(snapshot, money=19000))
    assert c.project is None and c.sights['slots'][1] == 0
    c.sights, c.look_for_sight = {key: seen for key, seen in c.sights.items() if key != 'slots'}, 0
    picked(c, snapshot, nav)[2]()
    after = replace(snapshot, money=29000, coins=50)
    c.observe(after)
    goal = c.goal(after, c.project)
    assert (goal.key, goal.targets) == ('collect_sight', ((MAPS['GAME_CORNER'], 14, 15),))


DRINKS = {'fresh_water': ('FRESH_WATER', 13), 'soda_pop': ('SODA_POP', 48), 'lemonade': ('LEMONADE', 49)}


@pytest.mark.parametrize('key, drink, number', [(key, *row) for key, row in DRINKS.items()])
def test_a_drink_is_bought_for_the_girl_on_the_roof_only_when_the_bag_has_none(key, drink, number):
    c, snapshot, _ = finished()
    row = sights.BY_KEY[key]
    snapshot = replace(snapshot, money=350, items=(), event_flags=flags('EVENT_GOT_POKEDEX'))
    flag, roof = f'EVENT_GOT_TM{number}', MAPS['CELADON_MART_ROOF']
    assert row.flag == flag and sights.ready(snapshot, row) and not sights.ready(replace(snapshot, money=349), row)
    assert not sights.ready(replace(snapshot, event_flags=flags('EVENT_GOT_POKEDEX', flag)), row)
    run = places.offer(row, 0)
    assert {spot for spot in c.goal(snapshot, run).targets} & {(roof, 10, 2)} and run['stop'] == 0
    held = replace(snapshot, items=((ITEMS[drink], 1),))
    # The purchase itself must not end the stop while the machine still talks.
    run['opened'] = True
    c.goal(held, run)
    assert run['stop'] == 0
    del run['opened']
    c.goal(held, run)
    assert run['stop'] == 1


@pytest.mark.parametrize('key, place', [('fresh_water', 0), ('soda_pop', 1), ('lemonade', 2)])
def test_the_right_drink_is_chosen_at_the_machine_and_from_the_girls_list(monkeypatch, key, place):
    c, snapshot, _ = finished()
    row, chosen = sights.BY_KEY[key], []
    monkeypatch.setattr(sights, 'select', lambda scr, target, **kwargs: chosen.append((target, kwargs)))
    policy = SimpleNamespace(collection=c, clock=0, reason='')
    held = {**dict(snapshot.items), **{ITEMS[drink]: 1 for drink, _ in DRINKS.values()}}
    c.project = {**places.offer(row, 0), 'opened': True}
    sights.look(policy, row, row.stops[0], 'FRESH WATER SODA POP LEMONADE', None, 'vending')
    c.project['stop'] = 1
    sights.look(policy, row, row.stops[1], 'GIVE HER A DRINK?', None, 'yes_no', items=held)
    sights.look(policy, row, row.stops[1], 'WHICH DRINK?', None, 'list', items=held)
    # A drink the bag lacks is not on her list.
    del held[ITEMS['FRESH_WATER']]
    press = sights.look(policy, row, row.stops[1], 'WHICH DRINK?', None, 'list', items=held)
    assert place or [action.button for action in press] == ['b']
    assert chosen ==[(place, {}), (0, {}), (place, {'scroll': True})] + [(place - 1, {'scroll': True})] * bool(place)


def test_the_tm_goes_to_the_pc_once_and_the_visit_ends_even_when_the_pc_takes_none(monkeypatch):
    c, snapshot, _ = finished()
    row, asked = sights.BY_KEY['fresh_water'], []
    policy = SimpleNamespace(collection=c, clock=0, reason='', goal=None, nav=None,
                             _menu_decision=lambda decision, s: asked.append(decision.request) or 'request')
    monkeypatch.setattr(sights, 'at_stop', lambda policy, s: True)
    c.project = {**places.offer(row, 0), 'stop': 2}
    s, scr = replace(snapshot, items=((213, 1),)), SimpleNamespace(text='LOG OFF')
    assert sights.act(policy, s, scr, 'pc_root', None) == 'request' and asked == [('deposit_item', 213)]
    assert [action.button for action in sights.act(policy, s, scr, 'pc_root', None)][:1] == ['b'] and len(asked) == 1


@pytest.mark.parametrize('key, stop, asked', [
    ('fresh_water', 0, 2), ('fresh_water', 1, 0), ('fresh_water', 2, 0), ('museum', 1, 2)])
def test_a_tm_on_its_way_to_the_pc_is_neither_sold_nor_taught(monkeypatch, key, stop, asked):
    from unittest.mock import Mock

    from pokesim.policies.strategic import StrategicPolicy
    _, snapshot, _ = finished()
    policy, choice = StrategicPolicy(1), Mock()
    policy.collection.project = {**places.offer(sights.BY_KEY[key], 0), 'stop': stop}
    policy.tm_moves = {213: 58}
    policy.shop.plan = Mock(return_value=SimpleNamespace(goal=choice.goal, prepared=False, abandon=None))
    monkeypatch.setattr(policy, '_commit_supplies', Mock())
    options = Mock(return_value=((), None, None))
    monkeypatch.setattr(policy, '_tm_options', options)
    policy._offer_supplies(snapshot, choice, False)
    policy._tm_offers(snapshot, choice.goal, False, choice)
    assert policy.shop.plan.call_count + options.call_count == asked


def test_the_journal_says_whether_a_spin_won():
    c, _, _ = finished()
    row = sights.BY_KEY['slots']
    policy = SimpleNamespace(collection=c, clock=0, reason='')
    for text, title in ((RED[1], row.told), (RED[0], row.lost)):
        c.project = {**places.offer(row, 0), 'stop': 1, 'opened': True, 'spins': places.SPINS}
        sights.look(policy, row, row.stops[1], text, None, 'dialogue', 50)
        assert c.activity_events.pop()['title'] == title
