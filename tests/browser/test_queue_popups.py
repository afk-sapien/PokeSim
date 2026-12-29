"""The request queue in the Pokédex and PC popups: its keys, forms and states, measured and used.

Set QUEUE_PICTURES to a folder to save a picture of every view.
"""
from dataclasses import replace
import os
from pathlib import Path
import re

import pytest

from conftest import refused, resize, settle
from pokesim.ram import PartyMon, StoredMon
from tests.fake_requests import HOUR, SHINY_OFF, evolve_options, fill, hunt, hunt_options, place, train, train_options
from test_flows import expect

PICTURES = os.environ.get('QUEUE_PICTURES')
SIZES = [(1440, 900), (768, 1024), (320, 700)]
THEMES = ['Light', 'Dark']
EEVEE, ABRA = 0x66, 0x94
LONG = "Trainer’s House 1F, Super Rod"

BOX = """selector => [...document.querySelectorAll(selector)].filter(el => el.checkVisibility()).map(el => {
  const r = el.getBoundingClientRect()
  return {x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom, text: el.textContent.trim()}
})"""
CUT = """root => {
  const dialog = document.querySelector(root)
  const edge = dialog.getBoundingClientRect()
  return [...dialog.querySelectorAll('*')].filter(el => el.checkVisibility() && !el.closest('.vh, .plate')).filter(el => {
    const r = el.getBoundingClientRect()
    const clips = (el.matches('button, .key') || getComputedStyle(el).overflowX !== 'visible') && el.tagName !== 'SELECT' && el.scrollWidth > el.clientWidth + 1
    return r.width && (r.right > edge.right + 0.5 || r.left < edge.left - 0.5 || clips)
  }).map(el => `${el.tagName}.${el.className} ${el.textContent.slice(0, 40)}`)
}"""


def boxes(page, selector):
    return page.evaluate(BOX, selector)


def same(values, slack=1):
    assert max(values) - min(values) <= slack, values


def picture(page, name):
    if PICTURES:
        size, theme = page.viewport_size['width'], page.evaluate('document.documentElement.dataset.theme')
        if name == 'line' or 'up-next' in name and 'drag' not in name:
            # The line is at the top, and a whole-page picture draws the pinned header where the page is scrolled to.
            page.evaluate('scrollTo(0, 0)')
        page.screenshot(path=str(Path(PICTURES) / f'{name}-{size}-{theme}.png'), full_page='up-next' in name)


def check_even(page, root, keys):
    """Nothing is cut or spills, keys that share a row are equally high, and a phone's keys are 44px and as wide
    as the row they fill."""
    page.wait_for_timeout(20)
    assert page.evaluate(CUT, root) == []
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    rows = {}
    for box in boxes(page, keys):
        rows.setdefault(round(box['y']), []).append(box)
    for row in rows.values():
        same([box['height'] for box in row])
        row.sort(key=lambda box: box['x'])
        if len(row) > 2 and page.viewport_size['width'] <= 640:
            same([after['x'] - before['right'] for before, after in zip(row, row[1:])])
        if page.viewport_size['width'] <= 640:
            assert min(box['height'] for box in row) >= 44
            same([box['width'] for box in row])
    if page.viewport_size['width'] <= 640:
        same([row[0]['x'] for row in rows.values()])
        same([row[-1]['right'] for row in rows.values()])
    return rows


@pytest.fixture
def adventure(game, page):
    """An Eevee in the party and an Eevee and an Abra in the first box. The page is on the PC or the Pokédex."""
    url, store, emu, _ = game
    party = (PartyMon(EEVEE, 80, 90, 34, 'BISCUIT', dvs=(12,) * 5, stat_exp=(900,) * 5, trainer_id=100, experience=39304),)
    boxed = (StoredMon(0, 0, EEVEE, 21, 'EEVEE', (33, 45, 0, 0), 21 ** 3, (3,) * 5, (0,) * 5, 100),
             StoredMon(0, 1, ABRA, 100, 'SPOON', (100, 0, 0, 0), 10 ** 6, (9,) * 5, (0,) * 5, 100))
    emu.snapshot = replace(emu.snapshot, party=party, stored_details=boxed, box_counts=(2,) + (0,) * 11,
                           owned=frozenset({1, 25, 133}), seen=frozenset({1, 25, 63, 133}),
                           stored_pokemon=tuple((p.box, p.species, p.level, p.nick) for p in boxed))
    emu.policy.answers['train'] = lambda target: train_options(34 if target['box'] is None else 21)
    emu.policy.answers['evolve'] = evolve_options()
    return url, emu


def mons(emu):
    from dataclasses import asdict
    return [asdict(mon) for mon in (*emu.snapshot.party, *emu.snapshot.stored_details)]


def dex(page, url, number=25):
    # The same page with another number after the # would not load again.
    page.goto('about:blank')
    page.goto(f'{url}/pokedex#{number:03}')
    page.locator('#detail[open]').wait_for()
    settle(page)


def pc(page, url, slot=1, box='party'):
    page.goto(f'{url}/pc?box={box}&slot={slot}')
    page.locator('#pc-detail[open]').wait_for()
    settle(page)


def theme(page, name):
    page.evaluate("name => document.querySelector(`[data-theme-choice='${name}']`).click()", name.lower())


def key(page, name):
    return page.locator('.queue-key button', has_text=re.compile(f'^{name}[^…]*$'))


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_hunt_form_is_even_at_every_size(page, adventure, width, height, look):
    url, emu = adventure
    emu.policy.answers['hunt'] = hunt_options(places=[
        place('grass:51', 'Viridian Forest, grass'), place('rod:9', LONG, 3, why='Needs a Super Rod first')])
    page.set_viewport_size({'width': width, 'height': height})
    dex(page, url)
    theme(page, look)
    check_even(page, '#dex-entry .pc-trade-action', '#dex-entry .pc-trade-action .key')
    picture(page, 'dex-keys')
    key(page, 'Hunt').click()
    settle(page)
    for name in ('Any catch', 'Shiny', 'DV rating'):
        page.get_by_role('button', name=name, exact=True).click()
        same([box['width'] for box in boxes(page, '#dex-request .segmented button')])
        same([box['height'] for box in boxes(page, '#dex-request .segmented button')])
        fields = boxes(page, '#dex-request .queue-form > .field, #dex-request .queue-pair, #dex-request .queue-expect')
        same([box['x'] for box in fields])
        same([box['width'] for box in fields])
        same([after['y'] - before['bottom'] for before, after in zip(fields, fields[1:])])
        pair = boxes(page, '#dex-request .queue-pair .field')
        same([box['width'] for box in pair])
        same([box['width'] for box in boxes(page, '#dex-request .queue-pair input')])
        check_even(page, '#dex-request', '#dex-request .queue-foot .key')
        picture(page, 'hunt-'+ name.lower().replace(' ', '-'))
    controls = boxes(page, '#dex-request :is(.segmented button, input, select)')
    assert min(box['height'] for box in controls) >= (44 if width <= 640 else 38)
    # One orange key in the form.
    assert page.locator('#dex-request .key--primary:visible').count() == 1


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_train_and_evolve_forms_are_even_at_every_size(page, adventure, width, height, look):
    url, emu = adventure
    emu.policy.answers['evolve'] = evolve_options(trade=['Espeon'])
    page.set_viewport_size({'width': width, 'height': height})
    pc(page, url)
    theme(page, look)
    page.locator('#pc-trade-action').scroll_into_view_if_needed()
    check_even(page, '#pc-detail', '#pc-trade-action .key')
    picture(page, 'pc-keys')
    for name in ('Train', 'Evolve'):
        key(page, name).click()
        settle(page)
        check_even(page, '#pc-detail', '#pc-request .queue-foot .key')
        if name == 'Evolve':
            rows = boxes(page, '.queue-choice')
            assert len(rows) == 3
            same([box['width'] for box in rows])
            same([after['y'] - before['bottom'] for before, after in zip(rows, rows[1:])])
            assert min(box['height'] for box in rows) >= 44
        picture(page, name.lower())
        page.keyboard.press('Escape')
        expect(key(page, name)).to_be_focused()


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_state_of_a_request_is_even_at_every_size(page, adventure, width, height, look):
    url, emu = adventure
    requests = fill(emu.policy.requests, hunt('a', encounters=9000), train('b', mons(emu)[0]))
    requests.run('a')
    requests._clock = 0
    requests.queue = replace(requests.queue, requests=(replace(requests.queue.requests[0], spent=int(3.2 * HOUR), seen=1284),
                                                       requests.queue.requests[1]))
    requests.wait('b', 'After the Champion, because the story comes first')
    page.set_viewport_size({'width': width, 'height': height})
    dex(page, url)
    theme(page, look)
    page.locator('#detail').evaluate('dialog => dialog.close()')
    line = boxes(page, '#queue-line')[0]
    top = boxes(page, '.identity')[0]
    assert abs(line['x'] - top['x']) <= 1 and line['height'] >= (44 if width <= 640 else 40)
    assert 'Hunting a shiny Pikachu, 1 more in the queue' in line['text']
    assert page.locator('.queue-line-text').evaluate('node => node.scrollWidth <= node.clientWidth')
    picture(page, 'line')
    dex(page, url)
    key(page, 'Hunt').click()
    settle(page)
    expect(page.locator('#dex-request .queue-status')).to_have_text('Running')
    check_even(page, '#dex-request', '#dex-request .queue-foot .key')
    cells = boxes(page, '#dex-request .meter i')
    assert len(cells) == 20 and page.locator('#dex-request .meter i.on').count() == 2
    same([box['width'] for box in cells])
    readings = boxes(page, '#dex-request .pc-sum')
    assert [box['text'] for box in readings] == ['In the queue1 of 2', 'Seen so far1,284 of 9,000', 'Time used3 h 12 m of 24 h']
    values = boxes(page, '#dex-request .pc-sum dd')
    assert all(value['right'] <= cell['right'] - 8 for value, cell in zip(values, readings))
    same([box['width'] for box in readings])
    picture(page, 'state-running')
    pc(page, url)
    key(page, 'Train').click()
    settle(page)
    expect(page.locator('#pc-request .queue-status')).to_contain_text('Waiting: After the Champion')
    check_even(page, '#pc-detail', '#pc-request .queue-foot .key')
    picture(page, 'state-waiting')


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_state_of_a_hunt_without_a_time_limit_has_no_meter(page, adventure, width, height, look):
    url, emu = adventure
    fill(emu.policy.requests, hunt('a', hours=None, encounters=500, spent=int(3.2 * HOUR), seen=12))
    emu.policy.requests.run('a')
    page.set_viewport_size({'width': width, 'height': height})
    dex(page, url)
    theme(page, look)
    key(page, 'Hunt').click()
    settle(page)
    expect(page.locator('#dex-request .pc-sum')).to_have_text(['In the queue1 of 1', 'Seen so far12 of 500', 'Time used3 h 12 m'])
    expect(page.locator('#dex-request .meter')).to_have_count(0)
    same([box['width'] for box in boxes(page, '#dex-request .pc-sum')])
    check_even(page, '#dex-request', '#dex-request .queue-foot .key')
    picture(page, 'state-no-limit')


def shown_places(page):
    return page.locator('[name="place"] option').all_text_contents()


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_place_list_holds_the_twenty_best_that_can_be_searched(page, adventure, width, height, look):
    url, emu = adventure
    open_places = [place(f'grass:{n}', f'Route {n}, grass', n) for n in range(1, 41)]
    # The slowest for any catch is the quickest for a shiny, and the next one never gives one.
    open_places[39]['frames']['shiny'] = HOUR
    open_places[0]['blocked'] = {'shiny': SHINY_OFF}
    emu.policy.answers['hunt'] = hunt_options(name='Magikarp', places=[
        *open_places, *(place(f'rod:{n}', LONG, why='Needs a Super Rod') for n in range(80))])
    page.set_viewport_size({'width': width, 'height': height})
    dex(page, url, 129)
    theme(page, look)
    key(page, 'Hunt').click()
    settle(page)
    assert shown_places(page) == ['Best place', *(f'Route {n}, grass' for n in range(1, 21))]
    if PICTURES:
        # A closed list shows one place, and no picture holds an open one.
        page.locator('[name="place"]').evaluate('list => { list.size = 21; list.style.height = "auto" }')
        picture(page, 'hunt-places')
        page.locator('[name="place"]').evaluate('list => { list.size = 0; list.style.height = "" }')
    picture(page, 'hunt-long-list')
    chosen = page.get_by_label('Place')
    chosen.select_option('grass:20')
    page.get_by_role('button', name='Shiny', exact=True).click()
    assert shown_places(page) == ['Best place', 'Route 40, grass', *(f'Route {n}, grass' for n in range(2, 21))]
    expect(chosen).to_have_value('grass:20')
    chosen.select_option('grass:40')
    page.get_by_role('button', name='Any catch', exact=True).click()
    # It is far down the list for any catch, and it stays.
    expect(chosen).to_have_value('grass:40')
    assert len(shown_places(page)) == 21
    chosen.select_option('grass:1')
    page.get_by_role('button', name='Shiny', exact=True).click()
    expect(chosen).to_have_value('')
    expect(page.locator('#queue-expect')).to_have_text('About 60 minutes at the current speed on average. It can take much longer.')


def test_places_that_cannot_be_searched_are_listed_when_none_can(page, adventure):
    url, emu = adventure
    emu.policy.answers['hunt'] = hunt_options(places=[place(f'rod:{n}', f'Route {n}, Super Rod', n, why='Needs a Super Rod') for n in range(1, 31)])
    dex(page, url)
    key(page, 'Hunt').click()
    assert shown_places(page) == ['Best place', *(f'Route {n}, Super Rod (Needs a Super Rod)' for n in range(1, 21))]
    assert page.locator('[name="place"] option:disabled').count() == 20
    expect(page.locator('#queue-expect')).to_have_text('No place can be searched right now. The hunt waits until one can.')


def test_a_shiny_hunt_is_added_without_a_limit(page, adventure):
    url, emu = adventure
    dex(page, url)
    key(page, 'Hunt').click()
    page.get_by_role('button', name='Shiny', exact=True).click()
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#dex-request .pc-sum')).to_have_text(['In the queue1 of 1', 'Seen so far0', 'Time used0 m'])
    [row] = emu.policy.requests
    assert (row.hours, row.encounters) == (None, None)


def test_a_field_that_holds_no_number_is_not_taken_for_no_limit(page, adventure, expected_errors):
    url, emu = adventure
    dex(page, url)
    key(page, 'Hunt').click()
    page.get_by_label('Stop after').fill('')
    page.get_by_label('Stop after').press_sequentially('1e')
    expect(page.locator('#queue-expect')).to_have_text('Choose from 1 to 999 game hours, or none.')
    expected_errors(*refused('/api/queue', 400))
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#dex-request .queue-error')).to_have_text('Choose from 1 to 999 game hours, or none')
    assert not emu.policy.requests


def test_a_hunt_is_added_with_what_the_form_says_and_then_shows_its_state(page, adventure):
    url, emu = adventure
    dex(page, url)
    key(page, 'Hunt').click()
    expect(page.locator('#copy-back, [data-act="back"]').locator('visible=true')).to_be_focused()
    hours, line = page.locator('#queue-form [name="hours"]'), page.locator('#queue-expect')
    expect(hours).to_have_value('2')
    expect(hours).to_have_accessible_name('Stop after')
    expect(line).to_have_text('About 30 minutes at the current speed on average. It can take much longer.')
    page.get_by_role('button', name='Shiny', exact=True).click()
    expect(hours).to_have_value('')
    # A limit only ends the turn of a shiny hunt.
    expect(hours).to_have_accessible_name('Give way after')
    assert hours.get_attribute('placeholder') == page.get_by_label('Or after').get_attribute('placeholder') == 'No limit'
    expect(line).to_have_text('About 40 hours at the current speed on average. It can take much longer.')
    page.get_by_role('button', name='DV rating', exact=True).click()
    expect(hours).to_have_value('2')
    page.get_by_role('button', name='3★ or better').click()
    expect(line).to_have_text('About 5 hours at the current speed on average. The limit of 2 game hours, 2 hours at this speed,'
                              ' is well under that, so it will probably end without one.')
    page.get_by_role('button', name='4★ perfect').click()
    expect(line).to_have_text('The odds are not known, so nobody can say how long it takes.')
    page.get_by_role('button', name='3★ or better').click()
    hours.fill('9')
    page.get_by_label('Or after').fill('500')
    page.get_by_label('Place').select_option('grass:83')
    # A person's own hours stay when another choice changes.
    page.get_by_role('button', name='Shiny', exact=True).click()
    expect(hours).to_have_value('9')
    # So does a field they emptied.
    hours.fill('')
    page.get_by_role('button', name='DV rating', exact=True).click()
    expect(hours).to_have_value('')
    hours.fill('9')
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#dex-request .queue-label')).to_have_text('Hunt a Pikachu with 3★ DVs or better (Power Plant, grass)')
    [row] = emu.policy.requests
    assert (row.hours, row.encounters, row.target['rating'], row.target['place']) == (9, 500, 3, 'grass:83')
    expect(page.locator('#dex-request [data-act="back"]')).to_be_focused()
    page.get_by_role('button', name='Cancel this request').click()
    expect(page.locator('#dex-entry')).to_be_visible()
    expect(key(page, 'Hunt')).to_be_focused()
    assert not emu.policy.requests
    # The key opens the form again once its options are back.
    key(page, 'Hunt').click()
    expect(page.locator('#queue-form')).to_be_visible()


def test_training_and_evolving_name_the_right_pokemon(page, adventure):
    url, emu = adventure
    pc(page, url, box=1)
    key(page, 'Train').click()
    page.get_by_label('Train to').select_option('50')
    page.get_by_label('Don’t evolve').check()
    expect(page.locator('#queue-expect')).to_have_text('About 6 hours at the current speed on average.')
    # Only a hunt has a limit to choose.
    expect(page.locator('#pc-request input[type="number"]')).to_have_count(0)
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#pc-request .queue-label')).to_have_text('Train Eevee to level 50 without evolving')
    readings = page.locator('#pc-request .pc-sum')
    expect(readings).to_have_text(['In the queue1 of 1', 'Level reached21', 'TargetLevel 50'])
    expect(page.locator('#pc-request .meter')).to_have_count(0)
    page.get_by_role('button', name='Back to EEVEE').click()
    key(page, 'Evolve').click()
    page.get_by_label('Jolteon').check()
    expect(page.locator('#queue-expect')).to_have_text('How long it takes is not known.')
    assert page.get_by_label('Flareon').is_disabled()
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#pc-request .queue-label')).to_have_text('Evolve Eevee into Jolteon')
    expect(readings).to_have_text(['In the queue2 of 2', 'Level reached21', 'TargetJolteon'])
    training, evolving = emu.policy.requests
    assert (training.hours, training.encounters, evolving.hours, evolving.encounters) == (72, None, 72, None)
    assert emu.policy.requests.protects(mons(emu)[1]) and not emu.policy.requests.protects(mons(emu)[0])
    assert (training.target['level'], training.target['evolve'], evolving.target['into']) == (50, False, 135)


@pytest.mark.parametrize('width,height', SIZES)
def test_a_pokemon_that_only_evolves_by_trade_is_pointed_to_trading(page, adventure, width, height):
    url, emu = adventure
    emu.policy.answers['evolve'] = evolve_options(choices=[], trade=['Alakazam'])
    page.set_viewport_size({'width': width, 'height': height})
    pc(page, url)
    key(page, 'Evolve').click()
    expect(page.locator('#pc-request .queue-reason')).to_have_text('Alakazam needs a trade. Trades are on the Trading page.')
    expect(page.locator('#pc-request').get_by_role('link', name='Trading page')).to_have_attribute('href', '/trading')
    assert not page.locator('#pc-request [data-act="add"], #pc-request input, #queue-expect').count()
    check_even(page, '#pc-detail', '#pc-request .queue-foot .key')
    picture(page, 'evolve-by-trade')


def test_the_poll_and_the_arrow_keys_leave_an_open_form_alone(page, adventure):
    url, emu = adventure
    dex(page, url)
    key(page, 'Hunt').click()
    page.get_by_label('Stop after').fill('37')
    page.get_by_label('Or after').fill('12')
    page.get_by_label('Or after').focus()
    # Another person's request and a new state both reach the page while the form is open.
    fill(emu.policy.requests, hunt('z', 'Hunt an Abra', 63))
    emu.snapshot = replace(emu.snapshot, seen=frozenset({1, 25, 63, 133, 150}), owned=frozenset({1, 25, 63, 133}))
    page.evaluate('() => refreshStatus()')
    expect(page.locator('#queue-line')).to_be_visible(timeout=8000)
    page.keyboard.press('ArrowRight')
    page.keyboard.press('ArrowLeft')
    expect(page.get_by_label('Stop after')).to_have_value('37')
    expect(page.get_by_label('Or after')).to_have_value('12')
    expect(page.get_by_label('Or after')).to_be_focused()
    expect(page.locator('#queue-name')).to_have_text('Pikachu')
    # An add to the queue as it was is sent again to the queue of now.
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#dex-request .queue-label')).to_have_text('Hunt a Pikachu')
    assert len(emu.policy.requests) == 2


def test_back_and_escape_return_to_the_same_place_in_the_popup(page, adventure):
    url, _ = adventure
    page.set_viewport_size({'width': 768, 'height': 600})
    dex(page, url)
    page.locator('#detail').evaluate('dialog => { dialog.scrollTop = 160 }')
    for leave in (lambda: page.get_by_role('button', name='Back to Pikachu').click(), lambda: page.keyboard.press('Escape')):
        # A real click would scroll the popup first.
        key(page, 'Hunt').evaluate('button => button.click()')
        assert page.locator('#detail').get_attribute('aria-labelledby') == 'queue-name'
        assert page.locator('#detail').evaluate('dialog => dialog.scrollTop') == 0
        leave()
        expect(key(page, 'Hunt')).to_be_focused()
        assert page.locator('#detail').evaluate('dialog => dialog.scrollTop') == 160
        assert page.locator('#detail').get_attribute('aria-labelledby') == 'detail-name'
    page.keyboard.press('Escape')
    assert not page.locator('#detail').evaluate('dialog => dialog.open')
    expect(page.locator('#grid [data-dex="25"]')).to_be_focused()
    # Closing over an open form leaves the next popup on its entry.
    page.locator('#grid [data-dex="25"]').click()
    key(page, 'Hunt').click()
    page.locator('#close-detail').click()
    page.locator('#grid [data-dex="25"]').click()
    expect(page.locator('#dex-entry')).to_be_visible()
    expect(page.locator('#dex-request')).to_be_hidden()


def test_a_key_is_left_out_when_it_never_applies_and_disabled_with_the_reason_when_not_now(page, adventure):
    url, emu = adventure
    emu.policy.answers['train'] = train_options(why='The Day Care has it')
    emu.policy.answers['evolve'] = evolve_options(offered=False)
    pc(page, url)
    expect(key(page, 'Evolve')).to_be_hidden()
    train_key = key(page, 'Train')
    assert train_key.get_attribute('aria-disabled') == 'true'
    before = boxes(page, '#pc-trade-action .key')
    train_key.focus()
    expect(page.locator('#queue-why-train')).to_be_visible()
    expect(page.locator('#queue-why-train')).to_have_text('The Day Care has it')
    assert boxes(page, '#pc-trade-action .key') == before
    assert page.evaluate(CUT, '#pc-detail') == []
    picture(page, 'key-disabled')
    train_key.click(force=True)
    expect(page.locator('#pc-request')).to_be_hidden()
    # Level 100 has nothing left to train, and a species with no wild place nothing to hunt.
    pc(page, url, slot=2, box=1)
    assert page.locator('.queue-key[data-kind="train"]').count() == 0
    dex(page, url, 150)
    assert key(page, 'Hunt').count() == 0 or emu.policy.asked[-1] == ('hunt', {'species': 150})


def test_the_keys_do_not_move_while_the_options_load(page, adventure):
    url, _ = adventure
    waiting = []
    page.route('**/api/queue/options*', lambda route: waiting.append(route))
    page.goto(f'{url}/pc?box=party&slot=1')
    page.locator('#pc-detail[open]').wait_for()
    page.wait_for_function('() => document.querySelectorAll(".queue-key").length === 2')
    while len(waiting) < 2:
        page.wait_for_timeout(20)
    before = boxes(page, '#pc-trade-action a')
    assert not key(page, 'Train').is_visible()
    for route in waiting:
        route.continue_()
    expect(key(page, 'Train')).to_be_visible()
    expect(key(page, 'Evolve')).to_be_visible()
    assert boxes(page, '#pc-trade-action a') == before


@pytest.mark.parametrize('width', [641, 860, 861])
def test_a_popup_wider_than_a_phone_holds_its_keys_in_one_row(page, adventure, width):
    url, _ = adventure
    page.set_viewport_size({'width': width, 'height': 900})
    for visit, dialog, count in ((pc, '#pc-detail', 5), (dex, '#detail', 4)):
        visit(page, url)
        keys = boxes(page, f'{dialog} .pc-trade-action .key')
        assert len(keys) == count
        same([box['y'] for box in keys])
        assert page.evaluate(CUT, dialog) == []


@pytest.mark.parametrize('width,height', SIZES)
def test_a_blocked_choice_says_why_and_where_the_setting_is(page, adventure, width, height):
    url, emu = adventure
    emu.policy.answers['hunt'] = hunt_options(success={'shiny': SHINY_OFF, 'dvs2': None, 'dvs3': None, 'dvs4': SHINY_OFF})
    page.set_viewport_size({'width': width, 'height': height})
    dex(page, url)
    key(page, 'Hunt').click()
    assert page.get_by_role('button', name='Shiny', exact=True).is_disabled()
    where = 'Change it in this adventure’s settings in the Library.'
    expect(page.locator('.queue-reason')).to_have_text(f'Shiny {SHINY_OFF}. {where}')
    page.get_by_role('button', name='DV rating', exact=True).click()
    expect(page.locator('.queue-reason')).to_have_text(f'Shiny, 4★ {SHINY_OFF}. {where}')
    assert page.get_by_role('button', name='4★ perfect').is_disabled()
    assert page.evaluate(CUT, '#dex-request') == []
    picture(page, 'hunt-blocked')


def test_a_refused_add_shows_its_reason_and_keeps_the_form(page, adventure, expected_errors):
    url, emu = adventure
    dex(page, url)
    key(page, 'Hunt').click()
    page.get_by_label('Stop after').fill('1000')
    expect(page.locator('#queue-expect')).to_have_text('Choose from 1 to 999 game hours, or none.')
    expected_errors(*refused('/api/queue', 400))
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#dex-request .queue-error')).to_have_text('Choose from 1 to 999 game hours, or none')
    # The same sentence is not said twice.
    expect(page.locator('#queue-expect')).to_have_text('')
    expect(page.get_by_label('Stop after')).to_have_value('1000')
    picture(page, 'hunt-refused')
    page.get_by_label('Stop after').fill('8')
    page.get_by_role('button', name='Add to queue').click()
    expect(page.locator('#dex-request .queue-label')).to_have_text('Hunt a Pikachu')


def test_someone_who_only_watches_sees_a_request_and_no_way_to_change_it(page, adventure, monkeypatch):
    from pokesim import config
    url, emu = adventure
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    dex(page, url)
    expect(key(page, 'Hunt')).to_be_hidden()
    fill(emu.policy.requests, hunt('a'))
    page.reload()
    settle(page)
    key(page, 'Hunt').click()
    expect(page.locator('#dex-request .queue-label')).to_have_text('Hunt a shiny Pikachu')
    assert page.get_by_role('button', name='Cancel this request').count() == 0


def test_the_line_goes_when_the_queue_is_empty_and_leads_to_the_queue(page, adventure):
    url, emu = adventure
    page.goto(url + '/pc')
    settle(page)
    expect(page.locator('#queue-line')).to_be_hidden()
    fill(emu.policy.requests, hunt('a'))
    expect(page.locator('#queue-line')).to_be_visible(timeout=8000)
    page.locator('#queue-line').click()
    page.wait_for_url('**/queue')
    expect(page.locator('.queue-row')).to_be_in_viewport()
    resize(page, 320, 700)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_a_request_just_added_links_to_the_queue(page, adventure):
    url, _ = adventure
    dex(page, url)
    key(page, 'Hunt').click()
    page.get_by_role('button', name='Add to queue').click()
    page.get_by_role('link', name='Open queue').click()
    page.wait_for_url('**/queue')
    expect(page.locator('.queue-row .queue-label')).to_have_count(1)
