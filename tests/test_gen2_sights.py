"""A finished Gold, Silver or Crystal run visits a place for the sight of it now and then (gen2/sights.py)."""
import json
from types import SimpleNamespace

import pytest

from pokesim.gen2 import collection, explore, gamecorner, kurt, ledger, postgame, red, sights
from pokesim.gen2.policy import Goal
from pokesim.gen2.policy.state import Saved
from pokesim.gen2.turns import LOOK as LOOK_AGAIN
from pokesim.planning.jobs import CATCH, MARATHON
from pokesim.planning.sights import DAY, LIMIT, LOOK, OWN, PICTURE, SETTLE
from pokesim.policies.marathon import INTERVAL
from test_gen2_requests import hunt, queue
from test_gen2_turns import ALL, Run

EVENING = {'wCurDay': 1, 'hHours': 20}
BOX = [''] * 12 + ['┌──────────────────┐'] + [''] * 5


@pytest.fixture
def run(data, monkeypatch):
    run = Run(data, monkeypatch)
    run.open, policy, state = dict(ALL), run.policy, run.state
    policy.clock, policy.menu = 10 * DAY, None
    policy.person = lambda snapshot, key, label, name, script: Goal(key, label, name, 1, 1, 'up')
    policy.reachable_path = lambda *args: []
    policy.storage_goal = lambda snapshot: Goal('storage', 'Storage', 'ECRUTEAK_POKECENTER_1F', 9, 2, 'up')
    # A finished game but for the gifts of the rows.
    run.events, run.bytes = set(data.events) - {row.flag for row in sights.BY_KEY.values()}, dict(EVENING)
    state.event, state.pockets['items'] = run.events.__contains__, []
    for member in state.party:
        member.friendship = 255
    state.text, state.tiles, state.script_running = '', [''] * 18, False
    run.mem = SimpleNamespace(byte=lambda name, place=0: run.bytes.get(name, 0), memory=None, data=data)
    monkeypatch.setattr(sights, 'clock_hour', lambda *_: run.bytes['hHours'])

    def walk():
        found = []
        sights.offer(SimpleNamespace(policy=policy, snapshot=state, survey=False, active=lambda: False,
                                     offer=lambda *args: found.append(args[-1]())), run.mem, Goal)
        return found[0] if found else None
    run.journey = walk
    run.arrive = lambda: sights.arrive(policy, state)
    return run


def only(monkeypatch, *keys):
    monkeypatch.setattr(sights, 'ROWS', tuple(sights.BY_KEY[key] for key in keys))


def look(run, text=None, frames=12, tiles=None):
    """The press for a box with ``text``, or for the overworld."""
    run.policy.clock += frames
    run.state.text, run.state.tiles = text or '', tiles or (BOX if text else [''] * 18)
    return sights.control(run.policy, run.state, run.mem)


@pytest.mark.parametrize('row', sights.BY_KEY.values(), ids=lambda row: row.key)
def test_every_row_names_a_person_of_the_cartridge_and_plain_words(row, data):
    if row.key in OWN and data.game != 'crystal':
        pytest.skip('Only Crystal has the show')
    assert len(row.stops) == 1 or row.lost or row.key in sights.KURT
    for stop in row.stops:
        assert (stop.map == sights.CENTER or isinstance(stop.who, tuple)
                or stop.who in {person['script'] for person in data.maps[data.map_ids[stop.map]]['objects']})
    assert row.flag is None or '.' in row.flag or row.flag in data.events
    assert not any(word in (row.title + row.told + row.lost).lower() for word in ('outing', 'sight'))


def test_the_diploma_comes_first_then_oak_and_then_one_place_a_day(run):
    assert run.decide() == 'sight' and run.policy.goal.label == 'Fetching the diploma for a finished Pokédex'
    assert run.policy.collection['sights'] == {'diploma': [run.policy.clock, 0]}
    run.policy.collection['sight'].update(stop=1, told=True)
    assert run.decide(60) != 'sight' and run.policy.collection['sights']['diploma'][1] == 1
    assert run.decide(LOOK_AGAIN) == 'sight' and run.policy.goal.map_name == 'OAKS_LAB'
    run.policy.collection['sight'].update(stop=1, told=True)
    run.decide(60)
    assert run.policy.collection['sight'] is None
    assert run.decide(LOOK_AGAIN) != 'sight'
    run.policy.clock += DAY
    assert run.decide() == 'sight'
    assert run.policy.goal.label == sights.BY_KEY[run.policy.collection['sight']['sight']].title
    assert run.policy.collection['sight']['sight'] not in ('diploma', 'oak')


@pytest.fixture
def left_over(run, monkeypatch):
    """A run with no work left whose places and race all rest."""
    policy, now = run.policy, run.policy.clock
    policy.completed['champion'] = 1
    # The memory of a whole decision here cannot say what Kurt has done.
    monkeypatch.setattr(sights, 'ROWS', tuple(row for row in sights.ROWS if row.key not in sights.KURT))
    # Every place was seen today and the race was run six hours ago, so all of them rest.
    seen = {row.key: [now - 100 - place, 1] for place, row in enumerate(sights.ROWS)}
    # One place has had no way there for days, which must not keep the race waiting.
    seen['oak'] = [1, 1]
    policy.collection.update(sights=dict(seen), marathon={'records': {}, 'next': now + INTERVAL // 2, 'clock': 'play'})
    monkeypatch.setattr(collection, 'league_verdict', lambda *args: None)
    monkeypatch.setattr(collection, 'league_funding', lambda policy, snapshot, Goal: Goal('funds_will', 'Meet Will', 'WILLS_ROOM', 1, 1))
    run.open = {}

    def race(policy, snapshot, mem, Goal, time, kind, start=True):
        if kind != 'marathon' or policy.clock < policy.collection['marathon']['next']:
            return None
        policy.collection['postgame'] = {**postgame.state(policy), 'activity': {'kind': 'marathon', 'checkpoint': 0}}
        return run.goal('postgame_marathon')
    monkeypatch.setattr(postgame, 'journey', race)
    return run


def test_with_no_work_left_visits_and_marathons_take_turns_and_a_finished_team_never_meets_the_league(left_over):
    run, had = left_over, []
    for _ in range(6):
        had.append(run.decide(LOOK_AGAIN))
        # The race or the visit is over.
        if had[-1] == MARATHON:
            run.policy.collection['marathon'] = {'records': {}, 'next': run.policy.clock + INTERVAL, 'clock': 'play'}
        run.policy.collection.update(postgame=None, sight=None)
        run.policy.turns.end(run.policy)
    assert had == [MARATHON, 'sight'] * 3


def test_with_no_work_left_the_league_runs_only_to_train_the_one_that_leads_and_once_a_day_also_after_a_reload(left_over):
    run, policy = left_over, left_over.policy
    run.state.party[0].level = 99
    before = dict(policy.collection)
    assert run.decide() == 'funding' and policy.goal.key == 'funds_will'
    assert policy.collection['funding'] == run.state.hall_of_fame_count + 1
    # The reload brings the collection of the older save back, and the monitor's tables stay.
    policy.collection = dict(before)
    assert run.decide() == MARATHON
    # A day later, with the places and the race at rest again.
    policy.clock += DAY
    policy.collection = {**before, 'sights': {key: [policy.clock, 1] for key in before['sights']},
                         'marathon': {**before['marathon'], 'next': policy.clock + DAY}}
    policy.turns.end(policy)
    assert run.decide() == 'funding'


def test_a_trade_that_can_run_goes_before_visits_marathons_and_the_league(left_over):
    left_over.state.party[0].level = 99
    left_over.due = {'npc_trades'}
    assert left_over.decide() == 'npc_trades'


def test_a_turn_goes_on_after_a_visit_and_the_queue_never_names_one(run, monkeypatch):
    only(monkeypatch, 'happiness')
    run.policy.collection['sights'] = {'happiness': [7 * DAY + 2 * LOOK_AGAIN, 1], 'oak': [8 * DAY, 1]}
    kind, job = run.decide(60), run.policy.turns.job
    assert run.decide(2 * LOOK_AGAIN) == 'sight' and run.policy.turns.job is job
    assert all(entry is not None for entry in run.policy.turns.coming)
    run.policy.collection['sight'].update(stop=1, told=True)
    assert run.decide(60) == kind and run.policy.turns.job == job
    run.policy.collection['sights'] = {}
    offers, *_ = collection.survey(run.policy, run.state, run.mem, Goal)
    assert not any(offer.key.startswith('sight') for offer in offers)


def test_a_request_and_other_short_work_go_first(run):
    run.due = {'stones'}
    assert run.decide() == 'stones' and not run.policy.collection.get('sight')
    run.due = set()
    run.policy.requests = queue(hunt('a'))
    assert run.decide() == 'request' and not run.policy.collection.get('sight')


def test_other_short_work_is_looked_for_once_a_minute_during_a_visit(run):
    run.policy.collection['sights'] = {'oak': [9 * DAY + 2 * LOOK_AGAIN, 1], 'diploma': [0, 1]}
    assert run.decide(60) == CATCH and run.decide(2 * LOOK_AGAIN) == 'sight'
    run.due = {'stones', 'gifts'}
    assert run.decide(60) == 'sight'
    assert run.decide(LOOK_AGAIN) == 'gifts'


@pytest.mark.parametrize('state', [
    {'tower': {'team': []}}, {'contest': {'day': 2}},
    {'postgame': {**postgame.state(SimpleNamespace(collection={})), 'activity': {'kind': 'marathon', 'checkpoint': 0}}}],
    ids=['tower', 'contest', 'marathon'])
def test_no_visit_starts_in_the_tower_a_contest_or_a_marathon(run, state):
    run.policy.collection.update(state)
    assert run.journey() is None


def test_no_visit_starts_in_the_league_or_before_red(run):
    run.policy.in_league = lambda snapshot: True
    assert run.journey() is None
    run.policy.in_league = lambda snapshot: False
    assert run.journey()
    run.policy.collection['sight'] = None
    del run.policy.completed['red']
    assert run.journey() is None


@pytest.mark.parametrize('key, bytes, is_open', [
    ('sibling_1', {}, True), ('sibling_1', {'wCurDay': 2}, False), ('tea', {}, False), ('tea', {'hHours': 15}, True),
    ('coins', {'hHours': 9}, False), ('coins', {'hHours': 10}, True), ('curse', {'hHours': 17}, False), ('curse', {}, True),
    ('trainer_house', {}, True), ('trainer_house', {'wDailyFlags1': 128}, False),
    ('older_barber', {'wCurDay': 9}, True), ('older_barber', {'wCurDay': 9, 'wDailyFlags2': 4}, False)])
def test_a_place_opens_on_its_day_at_its_hour_and_once_a_day(run, key, bytes, is_open):
    run.bytes.update(bytes)
    assert sights.ready(run.state, run.mem, sights.BY_KEY[key]) == is_open


def test_a_gift_waits_for_room_as_a_berry_does_and_comes_once(run):
    nugget, machine = sights.BY_KEY['nugget'], sights.BY_KEY['roar']
    run.state.pockets['items'] = [(9, 1)] * (explore.POCKET - explore.SPARE)
    assert sights.ready(run.state, run.mem, nugget)
    run.state.pockets['items'].append((9, 1))
    assert not sights.ready(run.state, run.mem, nugget) and sights.ready(run.state, run.mem, machine)
    run.events.add(machine.flag)
    assert not sights.ready(run.state, run.mem, machine)


def test_a_place_with_no_way_is_passed_over(run, monkeypatch):
    only(monkeypatch, 'happiness', 'roar')
    ids = run.policy.data.map_ids
    run.policy.reachable_path = lambda snapshot, mid, point: None if mid == ids['GOLDENROD_HAPPINESS_RATER'] else []
    assert run.journey().map_name == 'ROUTE_32'


def test_two_people_of_one_place_never_come_in_a_row(run, monkeypatch):
    only(monkeypatch, 'younger_barber', 'roar')
    run.bytes['wCurDay'] = 3
    run.policy.collection['sights'] = {'older_barber': [8 * DAY, 1], 'happiness': [7 * DAY, 1]}
    assert run.journey().map_name == 'ROUTE_32'


@pytest.mark.parametrize('counted, priority', [(0, 2), (1, 1)])
def test_a_talk_is_pictured_once_answered_yes_and_left_with_b(run, monkeypatch, counted, priority):
    only(monkeypatch, 'older_barber')
    run.policy.collection['sights'] = {'older_barber': [0, counted], 'roar': [7 * DAY, 1]}
    run.bytes['wCurDay'] = 2
    run.policy.goal = run.journey()
    assert look(run, 'A PASSER-BY') is None
    assert run.arrive() == 'a'
    assert look(run, 'Welcome!') == 'b'
    question = [''] * 8 + ['│ YES│', '', '│▶NO │', ''] + BOX[12:]
    assert look(run, 'Would you like me to do that? YES NO', tiles=question) == 'up'
    run.bytes['wMenuCursorY'] = 2
    assert look(run, 'Choose a POKéMON. CANCEL') == 'up'
    run.state.script_running = True
    assert look(run) == 'wait'
    presses = [look(run, 'There! All done!') for _ in range(LOOK // 12 + 1)]
    assert set(presses[:-1]) == {'wait'} and presses[-1] == 'b'
    entry, = run.policy.plan_events
    assert entry['title'] == 'The older barber in the Goldenrod Underground gave a haircut' and entry['type'] == 'visit'
    assert entry['priority'] == priority
    assert PICTURE < LOOK
    run.state.script_running = False
    look(run)
    look(run, frames=SETTLE)
    run.bytes['wDailyFlags2'] = 4
    assert run.journey() is None and run.policy.collection['sights']['older_barber'][1] == counted + 1


def pc_list(cursor):
    rows = [f'│{"▶" if label == cursor else " "}{label:<13}│' for label in ('BILL  PC', 'HALL OF FAME', 'TURN OFF')]
    return rows + [''] * 9 + ['┌──────────────────┐', '│Access whose PC?  │'] + [''] * 4


def test_the_pc_of_the_nearest_center_shows_a_team_of_the_hall_of_fame(run, monkeypatch):
    only(monkeypatch, 'hall_of_fame')
    goal = run.policy.goal = run.journey()
    assert (goal.map_name, goal.face, goal.label) == ('ECRUTEAK_POKECENTER_1F', 'up', sights.BY_KEY['hall_of_fame'].title)
    assert run.arrive() == 'a'
    run.state.script_running = True
    ask = 'Access whose PC? BILL PC HALL OF FAME TURN OFF'
    assert look(run, 'GOLD turned on the PC.') == 'b'
    # The list is drawn row by row.
    assert look(run, 'Access whose PC? BILL PC') == 'wait'
    assert look(run, ask, tiles=pc_list('BILL  PC')) == 'down' and look(run, ask, tiles=pc_list('HALL OF FAME')) == 'a'
    # Each of the six stays on the screen as long.
    presses = [look(run, '200-Time Famer CLEFABLE', tiles=[''] * 18) for _ in range(6 * LOOK // 12 + 1)]
    assert [place * 12 // LOOK for place, press in enumerate(presses) if press == 'a'] == [1, 2, 3, 4, 5]
    assert presses[-1] == 'b' and set(presses) == {'wait', 'a', 'b'} and presses.count('b') == 1
    entry, = run.policy.plan_events
    assert (entry['title'], entry['priority']) == ('Looked back at the Hall of Fame teams', 2)
    assert look(run, ask, tiles=pc_list('HALL OF FAME')) == 'b'
    run.state.script_running = False
    look(run)
    look(run, frames=SETTLE)
    assert run.journey() is None and run.policy.collection['sights']['hall_of_fame'][1] == 1


def test_a_team_left_open_by_a_visit_out_of_time_is_closed(run):
    from pokesim.gen2.policy import Policy
    policy = Policy(run.policy.data, seed=1, starter='cyndaquil')
    view = SimpleNamespace(text='200-Time Famer CLEFABLE', in_battle=0, tiles=[''] * 18,
                           map=run.policy.data.map_ids['ECRUTEAK_POKECENTER_1F'])
    assert policy._stray_menu(view).button == 'b'


def test_a_tile_starts_its_scene_before_the_bot_arrives_and_the_battle_is_left_to_the_battle_code(run, monkeypatch):
    only(monkeypatch, 'trainer_house')
    goal = run.journey()
    assert (goal.x, goal.y, goal.face) == (7, 3, None)
    run.state.map, run.state.x, run.state.y = run.policy.data.map_ids['TRAINER_HOUSE_B1F'], 7, 3
    assert look(run, 'Hi. Welcome') == 'b' and run.policy.collection['sight']['opened']
    run.state.in_battle = 2
    assert look(run, 'FIGHT') is None


def test_someone_who_is_gone_is_looked_for_again_and_then_given_up(run, monkeypatch):
    only(monkeypatch, 'happiness')
    run.policy.goal, visits = run.journey(), 0
    while run.policy.collection['sight'] and visits < 10:
        visits += 1
        run.arrive()
        look(run)
        look(run, 'RING RING')
        look(run)
        look(run, frames=SETTLE)
        run.journey()
    assert visits == sights.TRIES + 1 and run.policy.collection['sights'] == {'happiness': [10 * DAY, 0]}
    assert run.journey() is None and not getattr(run.policy, 'plan_events', None)


def test_a_visit_ends_at_its_limit_even_in_a_talk_that_never_ends(run, monkeypatch):
    only(monkeypatch, 'happiness')
    run.policy.goal = run.journey()
    run.arrive()
    assert look(run, 'Again') == 'b'
    assert look(run, 'Again', frames=LIMIT) is None
    assert run.journey() is None and run.policy.collection['sight'] is None


def test_a_visit_under_way_goes_on_the_same_from_a_save(run):
    run.policy.goal = run.journey()
    run.arrive()
    look(run, 'Certifies')
    saved = json.loads(json.dumps(Saved(collection=run.policy.collection).to_dict()))
    kept = run.policy.collection
    run.policy.collection = Saved.read(saved).collection
    assert run.policy.collection == kept and run.journey() == run.policy.goal


@pytest.fixture
def slots(run, monkeypatch):
    """The slot machines alone, with a Coin Case, money, and no job or kit that waits for any."""
    only(monkeypatch, 'slots')
    run.state.items, run.state.coins, run.state.money = [(run.policy.data.items['COIN_CASE'], 1)], 0, 30000
    run.short, run.kit = 0, True
    monkeypatch.setattr(sights, 'replace', lambda state, **changes: SimpleNamespace(**{**vars(state), **changes}))
    monkeypatch.setattr(collection, 'money_short', lambda policy, state: (run.short if state.money < run.short else 0, None))
    monkeypatch.setattr(red, 'affordable', lambda policy, state: run.kit)
    return run


@pytest.mark.parametrize('coins, money, short, kit, is_open', [
    (9, 0, 5000, False, True), (8, 20000, 0, True, True), (8, 19999, 0, True, False), (0, 30000, 29000, True, True),
    (0, 30000, 29001, True, False), (0, 30000, 0, False, False)])
def test_the_slot_machines_need_coins_or_money_no_job_and_no_kit_waits_for(slots, coins, money, short, kit, is_open):
    slots.state.coins, slots.state.money, slots.short, slots.kit = coins, money, short, kit
    assert bool(slots.journey()) == is_open
    assert not slots.policy.collection.get('funding') and not slots.policy.collection.get('mom')


def test_no_coins_are_played_while_a_prize_partner_is_missing_or_without_a_coin_case(slots):
    slots.state.coins, owned = 500, slots.state.owned
    slots.state.owned = owned - {gamecorner.prizes(slots.policy.data.game)[0][0]}
    assert slots.journey() is None
    slots.state.owned, slots.state.items = owned, []
    assert slots.journey() is None


def test_fifty_coins_are_bought_and_then_the_machine_is_played_and_left(slots):
    policy, state = slots.policy, slots.state
    policy.goal = slots.journey()
    assert policy.goal.map_name == 'GOLDENROD_GAME_CORNER' and policy.goal.face == 'up'
    assert slots.arrive() == 'a' and policy.menu == gamecorner.Coins(50)
    assert look(slots, 'Welcome!') is None
    policy.menu, state.coins, state.money = None, 50, 29000
    policy.goal = slots.journey()
    assert (policy.goal.x, policy.goal.y, policy.goal.face) == (11, 8, 'right') and slots.arrive() == 'a'
    question = [''] * 8 + ['│▶YES│', '', '│ NO │', ''] + BOX[12:]
    for spin in range(20):
        assert look(slots, 'Bet how many coins?') == 'a'
        state.coins -= 1
        assert look(slots, 'Start!') == 'a'
        assert look(slots, 'Darn!') == ('a' if spin < 19 else 'wait')
        assert look(slots, 'Play again? YES NO', tiles=question) == ('a' if spin < 19 else 'down')
    entry, = policy.plan_events
    assert entry['title'] == 'Lost every spin at the slot machines in Goldenrod City'
    look(slots)
    look(slots, frames=SETTLE)
    assert slots.journey() is None and policy.collection['sights']['slots'][1] == 1


def test_coins_are_not_bought_once_the_money_went_elsewhere_on_the_way(slots):
    assert slots.journey()
    slots.state.money = 19000
    assert slots.journey() is None and not slots.policy.collection['sight']


def test_a_machine_out_of_order_is_left_for_the_next_and_then_the_visit_is_given_up(slots):
    slots.state.coins = 500
    for y in (8, 9):
        slots.policy.goal = slots.journey()
        assert slots.policy.goal.y == y and slots.arrive() == 'a'
        assert look(slots, 'Out of order.') == 'a'
        look(slots)
        look(slots, frames=SETTLE)
    assert slots.journey() is None and slots.policy.collection['sights']['slots'][1] == 0


FRUIT, BALL = 85, 159
ORDERED, FREE_BALL = 'EVENT_GAVE_KURT_RED_APRICORN', 'EVENT_KURT_GAVE_YOU_LURE_BALL'


@pytest.fixture
def ball_maker(run, monkeypatch):
    """The visits to Kurt alone, with a ripe tree, room in the bag and nothing ordered yet."""
    only(monkeypatch, 'level_ball', 'apricorn')
    run.pc = ()
    monkeypatch.setattr(kurt, 'read_items', lambda *_: {'pc': run.pc})
    monkeypatch.setattr(kurt, 'kurt_works', lambda *_: run.bytes.get('wDailyFlags1', 0) & 1)
    run.events.clear()
    run.events.add(FREE_BALL)
    run.state.pockets.update(items=[(1, 1)] * 18, balls=[(4, 20)])
    run.elsewhere = {'roar': [7 * DAY, 1]}
    run.policy.collection['sights'] = dict(run.elsewhere)

    def talk(*texts):
        """Go to the next stop and turn the pages ``texts`` there."""
        run.policy.goal = run.journey()
        assert run.arrive() == ('a' if run.policy.goal.face else 'wait')
        for text in texts:
            for _ in range(LOOK // 12 + 1):
                press = look(run, text)
        look(run)
        look(run, frames=SETTLE)
        return run.policy.goal.map_name, press
    run.talk = talk
    return run


def test_the_visits_to_the_ball_maker_come_right_after_the_pokedex_and_the_hall_of_fame():
    # A place not seen yet comes in the table's order, one a game day, and he takes no order before his free ball is fetched.
    assert [row.key for row in sights.ROWS[:6]] == ['diploma', 'oak', 'hall_of_fame', 'lure_ball', 'level_ball', 'apricorn']


def pick(run):
    assert run.talk("Hey! It's RED APRICORN!") == ('ROUTE_37', 'b')
    run.state.pockets['items'] = [*run.state.pockets['items'], (FRUIT, 1)]


def give(run):
    assert run.talk("KURT: It'll take a day to make you a") == ('KURTS_HOUSE', 'b')
    run.state.pockets['items'] = [row for row in run.state.pockets['items'] if row[0] != FRUIT]
    run.events.add(ORDERED)
    run.bytes['wDailyFlags1'] = 1


def test_the_first_visit_to_the_ball_maker_picks_the_fruit_and_orders(ball_maker):
    run = ball_maker
    pick(run)
    give(run)
    entry, = run.policy.plan_events
    assert (entry['type'], entry['title'], entry['priority']) == ('visit', 'Kurt is making a Level Ball', 2)
    assert run.journey() is None and run.policy.collection['sights']['apricorn'][1] == 1
    # He works until the date changes.
    run.policy.collection['sights'] = dict(run.elsewhere)
    assert run.journey() is None
    run.bytes['wDailyFlags1'] = 0
    assert run.journey().map_name == 'KURTS_HOUSE' and run.policy.collection['sight']['sight'] == 'level_ball'


def take(run):
    assert run.talk('KURT: Ah, GOLD! I just finished')[0] == 'KURTS_HOUSE'
    run.events.discard(ORDERED)
    run.state.pockets['balls'].append((BALL, 1))


@pytest.mark.parametrize('counted, priority', [(0, 2), (1, 1)])
def test_the_ball_is_taken_and_the_next_one_ordered(ball_maker, counted, priority):
    run = ball_maker
    run.events.add(ORDERED)
    run.policy.collection['sights'] = {**run.elsewhere, 'level_ball': [0, counted]}
    take(run)
    pick(run)
    give(run)
    entry, = run.policy.plan_events
    assert (entry['title'], entry['priority']) == ('Kurt in Azalea Town made a Level Ball', priority)
    assert run.journey() is None and run.policy.collection['sights']['level_ball'][1] == counted + 1


def test_a_fruit_he_does_not_take_right_after_a_ball_waits_for_the_next_visit(ball_maker):
    # Gold and Silver want the house left first, which the walk to the tree does. With a fruit at hand there is none.
    run = ball_maker
    run.events.add(ORDERED)
    run.state.pockets['items'].append((FRUIT, 1))
    take(run)
    for _ in range(2):
        assert run.talk('KURT: That turned out great.')[0] == 'KURTS_HOUSE'
    assert run.journey() is None and run.policy.collection['sights']['level_ball'][1] == 1
    run.policy.collection['sights']['roar'] = [run.policy.clock, 1]
    run.policy.clock += DAY
    assert run.journey().map_name == 'KURTS_HOUSE' and run.policy.collection['sight']['sight'] == 'apricorn'


def test_the_fruit_is_chosen_in_the_list(ball_maker):
    run = ball_maker
    run.state.pockets['items'].append((FRUIT, 1))
    run.policy.goal = run.journey()
    assert run.arrive() == 'a'
    rows = [''] * 2 + ['│ BLU APRICORN │', '│▶RED APRICORN │', '│ CANCEL │'] + [''] * 7 + BOX[12:]
    assert look(run, 'RED APRICORN CANCEL', tiles=rows) == 'a'
    rows[2:4] = ['│▶BLU APRICORN │', '│ RED APRICORN │']
    assert look(run, 'RED APRICORN CANCEL', tiles=rows) == 'down'
    # Crystal then asks how many, with one as the answer it offers.
    rows[2:4] = ['│ BLU APRICORN │', '│▷RED APRICORN │']
    assert look(run, '▷RED APRICORN CANCEL ×01', tiles=rows) == 'a'


def test_the_fruit_leaves_one_place_free_and_waits_for_the_next_visit_in_the_bag(ball_maker):
    run, items = ball_maker, ball_maker.state.pockets['items']
    items.append((2, 1))
    assert run.journey() is None
    items[-1] = (FRUIT, 1)
    run.bytes.update(wDailyFlags1=16, wFruitTreeFlags=1)
    assert run.journey().map_name == 'KURTS_HOUSE'
    unit = next(unit for unit in ledger.units(run.policy.data, run.state) if unit.detail == FRUIT)
    assert unit.value == ledger.PRICELESS


@pytest.mark.parametrize('held, stored, ready, place', [
    (4, 0, False, 'ROUTE_37'), (5, 0, False, None), (2, 3, False, None), (5, 0, True, 'KURTS_HOUSE')])
def test_five_balls_are_enough_but_a_finished_one_is_taken(ball_maker, held, stored, ready, place):
    run = ball_maker
    run.state.pockets['balls'].append((BALL, held))
    run.pc = ((BALL, stored),)
    if ready:
        run.events.add(ORDERED)
    goal = run.journey()
    assert (goal and goal.map_name) == place


@pytest.mark.parametrize('blocked', ['picked', 'busy', 'free ball first', 'ball pocket full'])
def test_nothing_is_ordered_or_taken_while_it_cannot_be(ball_maker, blocked):
    run = ball_maker
    if blocked == 'picked':
        # The tree on Route 37 is number 17 of all trees.
        run.mem.byte = lambda name, place=0: {'wDailyFlags1': 16, 'wFruitTreeFlags': int(place == 2)}.get(name, 0)
    elif blocked == 'busy':
        run.bytes['wDailyFlags1'] = 1
    elif blocked == 'free ball first':
        run.events.discard(FREE_BALL)
    else:
        run.events.add(ORDERED)
        run.state.pockets['balls'] = [(item, 1) for item in range(1, 13)]
    assert run.journey() is None


@pytest.mark.parametrize('sign', ['EVENT_CAN_GIVE_GS_BALL_TO_KURT', 'EVENT_FOREST_IS_RESTLESS', 'GS_BALL'])
def test_no_ball_is_ordered_while_the_gs_ball_waits_for_the_ball_maker(ball_maker, data, sign):
    if data.game != 'crystal':
        pytest.skip('Only Crystal has the GS Ball')
    run = ball_maker
    assert run.journey().map_name == 'ROUTE_37'
    run.policy.collection['sight'] = None
    if sign == 'GS_BALL':
        run.state.items = [(data.items[sign], 1)]
    else:
        run.events.add(sign)
    run.policy.collection['sights'] = dict(run.elsewhere)
    assert run.journey() is None
    # A finished ball is still taken, unless he waits outside because of the forest.
    run.events.add(ORDERED)
    goal = run.journey()
    assert (goal and goal.map_name) == (None if sign == 'EVENT_FOREST_IS_RESTLESS' else 'KURTS_HOUSE')
