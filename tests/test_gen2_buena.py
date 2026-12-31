"""Crystal tells Buena the password of her radio show each evening and takes a Rare Candy for three points (gen2/buena.py)."""
import pytest

from pokesim.gen2 import buena, sights
from pokesim.gen2.menus import Radio
from pokesim.planning.sights import DAY, LOOK, PICTURE, SETTLE, latest
from test_gen2_sights import BOX, look, only, run  # noqa: F401

HEARD, PLAYED = {'wDailyFlags2': 128}, {'wSwarmFlags': 1}
WORDS = ['┌──────────┐', '│▶PIKACHU  │', '│          │', '│ RATTATA  │', '│          │', '│ GEODUDE  │', '└──────────┘'] + [''] * 11
PRIZES = ['┌────────────────┐', '│▶ULTRA BALL   2 │', '│ FULL RESTORE 2 │', '│ NUGGET       3 │', '│ RARE CANDY   3 │',
          '└────────────────┘', '┌──────────┐', '│Points  3 │'] + [''] * 4 + BOX[12:]


@pytest.fixture
def studio(run, data, monkeypatch):  # noqa: F811
    if data.game != 'crystal':
        pytest.skip('Only Crystal has the show')
    only(monkeypatch, 'buena', 'buena_prize', 'hall_of_fame', 'happiness')
    run.time, run.stored = {'hours': 20, 'minutes': 0}, ()
    monkeypatch.setattr(buena, 'read_clock', lambda *_: run.time)
    monkeypatch.setattr(buena, 'read_buena', lambda *_: {
        'points': run.bytes.get('wBlueCardBalance', 0), 'word': run.bytes.get('wBuenasPassword', 0) & 15,
        'heard': run.bytes.get('wDailyFlags2', 0) >> 7, 'played': run.bytes.get('wSwarmFlags', 0) & 1})
    monkeypatch.setattr(buena, 'read_items', lambda *_: {'items': tuple(run.state.pockets['items']), 'pc': run.stored})
    # The other places were visited an hour ago.
    run.policy.collection['sights'] = {key: [run.policy.clock - DAY // 24, 1] for key in ('hall_of_fame', 'happiness')}

    def at():
        run.policy.goal = goal = run.journey()
        return goal and (run.policy.collection['sight']['sight'], goal.map_name)
    run.at = at
    return run


def talk(studio, best):
    """Talk until ``best`` was pictured and the talk is over."""
    studio.policy.goal = studio.journey()
    assert studio.arrive() == 'a'
    look(studio, best)
    look(studio, best, PICTURE)
    look(studio, best, LOOK)
    look(studio)
    look(studio, frames=SETTLE)
    return studio.policy.plan_events


def test_only_crystal_visits_her(run, data, monkeypatch):  # noqa: F811
    if data.game == 'crystal':
        pytest.skip('Crystal has the show')
    only(monkeypatch, 'buena', 'buena_prize')
    assert run.journey() is None


def test_she_has_a_turn_of_her_own_each_evening_beside_the_one_place_a_day(studio):
    assert studio.at() == ('buena', 'RADIO_TOWER_2F')
    studio.policy.collection['sight'] = None
    # A failed visit waits for the next evening, and so does one she already had an answer in.
    assert studio.at() is None
    studio.policy.clock += DAY
    assert studio.at() == ('buena', 'RADIO_TOWER_2F')
    studio.policy.collection['sight'] = None
    studio.policy.clock += DAY
    studio.bytes.update(PLAYED)
    assert studio.at() != ('buena', 'RADIO_TOWER_2F')


def test_her_turn_moves_no_other_visit(studio):
    before = latest(studio.policy.collection['sights'])
    assert studio.at() == ('buena', 'RADIO_TOWER_2F')
    assert latest(studio.policy.collection['sights']) == before
    studio.policy.collection['sight'] = None
    kept = studio.policy.collection['sights']
    kept['hall_of_fame'][0], kept['happiness'][0] = studio.policy.clock - 3 * DAY, studio.policy.clock - 2 * DAY
    assert studio.at()[0] == 'hall_of_fame'


@pytest.mark.parametrize('hours, minutes, opens', [
    (17, 59, False), (18, 0, True), (23, 29, True), (23, 30, False), (0, 10, False)])
def test_a_visit_that_would_run_past_midnight_does_not_start(studio, hours, minutes, opens):
    studio.time = {'hours': hours, 'minutes': minutes}
    assert bool(studio.at()) == opens


def test_a_visit_under_way_goes_on_until_midnight_and_ends_there(studio):
    assert studio.at()
    studio.time = {'hours': 23, 'minutes': 45}
    assert studio.at()
    studio.time = {'hours': 0, 'minutes': 0}
    assert studio.at() is None and studio.policy.collection['sight'] is None


def test_the_card_comes_first_then_the_radio_beside_her_and_then_the_word(studio):
    met = 'EVENT_MET_BUENA'
    studio.events.discard(met)
    assert studio.at() and studio.arrive() == 'a' and studio.policy.menu is None
    studio.events.add(met)
    studio.policy.collection['sight'].pop('opened')
    assert studio.at() and studio.arrive() == 'wait'
    assert studio.policy.menu == Radio(knob=buena.STATION, bit='wDailyFlags2.7')
    studio.policy.menu = None
    studio.bytes.update(HEARD)
    assert studio.at() and studio.arrive() == 'a' and studio.policy.menu is None


def test_the_word_the_show_named_is_chosen(studio):
    studio.bytes.update(HEARD, wBuenasPassword=0x42, wMenuCursorY=1)
    assert studio.at() and studio.arrive() == 'a'
    studio.state.script_running = True
    presses = []
    for cursor in (1, 2, 3):
        studio.bytes['wMenuCursorY'] = cursor
        presses.append(look(studio, 'PIKACHU RATTATA GEODUDE', tiles=WORDS))
    assert presses == ['down', 'down', 'a']


def test_her_question_for_the_phone_number_gets_a_no_and_every_other_one_a_yes(studio):
    studio.bytes.update(HEARD)
    assert studio.at() and studio.arrive() == 'a'
    asks = [''] * 7 + ['              ┌────┐', '              │▶YES│', '              │ NO │', '              └────┘', ''] + BOX[12:]
    assert look(studio, 'YES NO Do you remember today’s password?', tiles=asks) == 'a'
    assert look(studio, 'YES NO How would you like my phone number?', tiles=asks) == 'down'
    asks[8:10] = ['              │ YES│', '              │▶NO │']
    assert look(studio, 'YES NO How would you like my phone number?', tiles=asks) == 'a'


def test_the_first_point_is_pictured_and_the_later_ones_are_quiet(studio):
    studio.bytes.update(HEARD)
    for day, priority in enumerate((2, 1)):
        studio.policy.clock += DAY
        studio.bytes['wSwarmFlags'] = 0
        event = talk(studio, 'BUENA: YIPPEE! That’s right!')[-1]
        assert (event['title'], event['priority']) == ('Told Buena the password on the radio show', priority)
        studio.bytes.update(PLAYED)
        studio.at()
        assert studio.policy.collection['sights']['buena'][1] == day + 1
        studio.policy.collection['sight'] = None


def test_three_points_buy_a_rare_candy_right_after_and_each_one_is_shown(studio):
    studio.bytes.update(PLAYED, wBlueCardBalance=2)
    assert studio.at() is None
    studio.bytes['wBlueCardBalance'] = 3
    for _ in range(2):
        studio.policy.clock += DAY
        event = talk(studio, 'BUENA: Here you go!')[-1]
        assert (event['title'], event['priority']) == ('Got a Rare Candy from Buena', 2)
        studio.at()
        assert studio.policy.collection['sight'] is None


def test_the_third_point_leads_straight_to_the_counter_beside_her(studio):
    studio.bytes.update(HEARD, wBlueCardBalance=2)
    talk(studio, 'BUENA: YIPPEE! That’s right!')
    studio.bytes.update(PLAYED, wBlueCardBalance=3)
    assert studio.at() == ('buena_prize', 'RADIO_TOWER_2F')
    assert studio.policy.collection['sights']['buena'][1] == 1


def test_the_candy_is_chosen_in_the_list_and_left_alone_when_the_points_are_gone(studio):
    studio.bytes.update(PLAYED, wBlueCardBalance=3)
    assert studio.at() == ('buena_prize', 'RADIO_TOWER_2F') and studio.arrive() == 'a'
    text = 'ULTRA BALL 2 FULL RESTORE 2 NUGGET 3 RARE CANDY 3 Points 3 Which prize would you like?'
    assert look(studio, text, tiles=PRIZES) == 'down'
    rows = [row.replace('▶', ' ').replace(' RARE', '▶RARE') for row in PRIZES]
    assert look(studio, text, tiles=rows) == 'a'
    studio.bytes['wBlueCardBalance'] = 0
    assert look(studio, text, tiles=rows) == 'b'


@pytest.mark.parametrize('held, stored, buys', [
    ([], (), True), ([(200, 1)] * 18, (), True), ([(200, 1)] * 19, (), False),
    ([(200, 1)] * 19 + ['candy'], (), True), (['full'], (), False), ([], [(200, 1)] * 50, False), ([], [(200, 1)] * 49 + ['candy'], True)])
def test_the_points_stay_when_the_bag_or_the_pc_has_no_place_for_a_candy(studio, data, held, stored, buys):
    kinds = {'candy': (data.items['RARE_CANDY'], 5), 'full': (data.items['RARE_CANDY'], 99)}
    studio.state.pockets['items'] = [kinds.get(row, row) for row in held]
    studio.stored = tuple(kinds.get(row, row) for row in stored)
    studio.bytes.update(PLAYED, wBlueCardBalance=30)
    assert bool(studio.at()) == buys
    studio.policy.collection['sight'] = None
    # At 30 points she sends the player away.
    studio.bytes['wSwarmFlags'] = 0
    studio.policy.clock += DAY
    assert (studio.at() or ('',))[0] != 'buena'


def test_the_radio_is_silent_before_it_is_closed(studio):
    radio, screen = Radio(knob=buena.STATION, bit='wDailyFlags2.7'), studio.state
    screen.text, screen.tiles = '', [''] * 18
    radio.phase = 'tune'
    studio.bytes.update(wPokegearCard=3, wRadioTuningKnob=buena.STATION - 2, wDailyFlags2=0)
    assert radio.step(screen, studio.mem) == 'up'
    studio.bytes['wRadioTuningKnob'] = buena.STATION
    assert [radio.step(screen, studio.mem) for _ in range(3)] == ['wait'] * 3
    studio.bytes.update(HEARD)
    assert radio.step(screen, studio.mem) == 'wait'
    pressed = []
    while (button := radio.step(screen, studio.mem)) == 'up':
        studio.bytes['wRadioTuningKnob'] += 2
        pressed.append(button)
    assert pressed and studio.bytes['wRadioTuningKnob'] not in (16, 28, 32, 40, 52, 64, 72, 78, 80)
    while button == 'wait':
        button = radio.step(screen, studio.mem)
    assert button == 'b'
