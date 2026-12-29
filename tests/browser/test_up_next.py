"""The Queue page: its rows, moving them by drag and by key, what the poll leaves alone, and the line on Live."""
from dataclasses import replace

import pytest

from conftest import refused, settle
from pokesim import config
from pokesim.planning import jobs
from pokesim.planning import queue as record
from tests.fake_requests import HOUR, fill, hunt
from test_flows import expect
from test_queue_popups import CUT, SIZES, THEMES, boxes, picture, same, theme

LONG = 'Hunt a Kangaskhan with 3★ DVs or better (Safari Zone, north area, Super Rod)'


def ids(emu):
    return [row.id for row in emu.policy.requests]


@pytest.fixture
def live(game, page):
    """Four requests, the first one running, and three that ended."""
    url, _, emu, _ = game
    requests = emu.policy.requests
    fill(requests, *(hunt(name, f'Hunt an old {name}', species) for name, species in (('x', 1), ('y', 2), ('z', 3))))
    requests.queue = record.end(record.end(requests.queue, 'x', record.DONE, 10), 'y', record.SPENT, 20)
    requests.edit({'op': 'cancel', 'id': 'z'})
    fill(requests, hunt('a', encounters=9000), hunt('b', LONG, 115, 'any', 2), hunt('c', 'Hunt an Abra', 63, 'any', 2),
         hunt('d', 'Hunt a Ditto', 132, 'any', 72))
    rows = requests.queue.requests
    requests.queue = replace(requests.queue, requests=(replace(rows[0], spent=int(3.2 * HOUR), seen=1284), *rows[1:3],
                                                       replace(rows[3], spent=70 * HOUR, seen=9)))
    requests.run('a')
    requests.wait('b', 'Needs a Super Rod first')
    plain = emu.status
    emu.status = lambda: {**plain(), 'strategy': {'collection': {'version': 'red'}, 'objective': {
        'key': 'dex', 'label': 'Catch every missing Pokémon in Kanto', 'reason': 'Twelve entries are missing'}}}
    return url, emu


def open_queue(page, url, width=1440, height=900):
    page.set_viewport_size({'width': width, 'height': height})
    page.goto(url + '/queue')
    page.locator('#up-next').wait_for()
    settle(page)


def order(page):
    return page.eval_on_selector_all('#queue-list > li', 'rows => rows.map(row => row.dataset.id)')


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_page_has_even_rows(page, live, width, height, look):
    url, _ = live
    open_queue(page, url, width, height)
    theme(page, look)
    head, queued, ended = (boxes(page, selector)[0] for selector in ('.identity', '.queue-panel', '#queue-done'))
    assert head['bottom'] <= queued['y'] and queued['bottom'] <= ended['y']
    same([queued['x'], ended['x'], head['x']])
    same([queued['width'], ended['width']])
    assert page.evaluate(CUT, '#up-next') == []
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    count = 4
    # The running request cannot be moved, so it has no grip. The two that have not started have no meter.
    for selector, wanted in (('.queue-row', count), ('.queue-row .meter', 2), ('.queue-row .queue-place', count),
                             ('.queue-row .queue-moves', count), ('.queue-row .queue-what', count)):
        found = boxes(page, selector)
        assert len(found) == wanted, selector
        same([box['x'] for box in found])
        same([box['width'] for box in found])
    # The running request has a key to skip it and one to remove it, and the others an arrow each way before that.
    skip, last, *keys = boxes(page, '.queue-moves .key')
    same([skip['y'], last['y']])
    same([box['x'] for box in (last, *keys[2::3])])
    same([box['right'] for box in (skip, *keys[1::3])])
    same([box['width'] for box in (last, *keys)])
    same([box['height'] for box in (skip, last, *keys)])
    for row in range(count - 1):
        three = keys[row * 3:row * 3 + 3]
        same([box['y'] for box in three])
        same([after['x'] - before['right'] for before, after in zip(three, three[1:])])
    keys += skip, last
    assert min(box['height'] for box in keys) >= (44 if width <= 640 else 40)
    assert min(box['width'] for box in keys) >= 40
    title, lede = (boxes(page, selector)[0] for selector in ('h1', '.identity-lede'))
    assert width <= 860 or lede['x'] > title['right'] and lede['bottom'] <= title['bottom'] + 8
    # How to add more stays by the heading, while the large keys belong to an empty queue.
    heading, *more = [*boxes(page, '#up-next-heading'), *boxes(page, '#queue-more > *')]
    assert [link['text'] for link in more] == ['Hunt from the Pokédex', 'Run a marathon', 'Train or evolve from the PC']
    # They follow each other like words, so no column leaves a gap.
    assert all(after['x'] - before['right'] <= 16.5 for before, after in zip(more, more[1:]) if after['y'] == before['y'])
    assert len({link['y'] for link in more}) <= 2
    assert more[0]['x'] > heading['right'] if width > 640 else min(link['height'] for link in more) >= 44
    assert not boxes(page, '#queue-add')
    again = boxes(page, '[data-again]')
    # The request that reached its goal has none.
    assert len(again) == 2
    same([box['width'] for box in again])
    assert width > 640 or min(box['height'] for box in again) >= 44
    picture(page, 'up-next')


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_live_has_one_line_that_leads_to_the_queue(page, live, width, height, look):
    url, emu = live
    page.set_viewport_size({'width': width, 'height': height})
    page.goto(url)
    line = page.locator('#queue-line')
    expect(line).to_contain_text('Hunting a shiny Pikachu, 3 more in the queue')
    theme(page, look)
    settle(page)
    assert not boxes(page, '#up-next')
    game, party, queue, plan = (boxes(page, selector)[0] for selector in ('.watch-stage', '#team', '#queue-line', '#strategy-panel'))
    if width <= 640:
        assert game['bottom'] <= queue['y'] and queue['bottom'] <= plan['y'] and plan['bottom'] <= party['y']
    else:
        assert max(game['bottom'], party['bottom']) <= queue['y'] and queue['bottom'] <= plan['y']
    same([queue['x'], plan['x'], game['x']])
    same([queue['width'], plan['width']])
    # On a phone the name of the page is there for a screen reader alone.
    assert [cut for cut in page.evaluate(CUT, '#queue-line') if width > 640 or 'queue-line-name' not in cut] == []
    picture(page, 'up-next-live')
    emu.policy.requests.running = None
    expect(line).to_contain_text('Waiting: Hunt a shiny Pikachu, 3 more in the queue')
    line.click()
    page.wait_for_url('**/queue')


def test_live_shows_no_line_for_an_empty_queue(page, game):
    page.goto(game[0])
    page.wait_for_function('() => document.querySelector("#app-version").textContent.startsWith("v")')
    page.evaluate('() => refreshState()')
    expect(page.locator('#queue-line')).to_be_hidden()


def test_the_rows_say_what_each_request_does(page, live):
    url, _ = live
    open_queue(page, url)
    expect(page.locator('#queue-count')).to_have_text('4 of 20 requests')
    # The row says it runs, so the page names it once.
    assert page.locator('#up-next').inner_text().count('Hunt a shiny Pikachu') == 1
    status = page.locator('.queue-row .queue-status')
    expect(status).to_have_text(['Running', 'Waiting: Needs a Super Rod first', 'Waiting its turn', 'Waiting its turn'])
    expect(page.locator('.queue-row .queue-note')).to_have_text([
        '3 h 12 m of 24 h, 1,284 of 9,000 seen', 'Up to 2 h', 'Up to 2 h', '70 h of 72 h, 9 seen'])
    expect(page.locator('#queue-done .queue-status')).to_have_text(
        ['Cancelled', 'Stopped at its limit', 'Done'])
    expect(page.locator('#queue-ended-heading')).to_have_text('Recently ended')


def test_a_training_and_an_evolution_that_ended_say_what_came_of_them(page, game):
    url, _, emu, _ = game
    requests = emu.policy.requests
    fill(requests, {'id': 't', 'kind': 'train', 'label': 'Train Eevee to level 50', 'hours': 72, 'spent': HOUR,
                    'target': {'key': 'k', 'level': 50, 'evolve': True}},
         {'id': 'e', 'kind': 'evolve', 'label': 'Evolve Eevee into Jolteon', 'hours': 72, 'spent': HOUR,
          'target': {'key': 'n', 'into': 135, 'item': 33}})
    requests.finish('t')
    requests.finish('e')
    open_queue(page, url)
    expect(page.locator('#queue-done .queue-status')).to_have_text(['Evolved', 'Reached level 50'])
    assert not boxes(page, '[data-again]')


def own_jobs(emu):
    """The bot trains, and three jobs follow."""
    policy = emu.policy
    policy.requests.run(None)
    first, *later = (replace(job, turn=job.id) for job in (
        jobs.train('Eevee', 133, 50, 'key'), jobs.catch('Abra', 63, False), jobs.better('Kangaskhan', 115), jobs.marathon()))
    policy.now, policy.ranked = jobs.Now(first), tuple(later)
    policy.jobs.tick(policy, emu.snapshot)
    return policy


def test_the_bots_own_jobs_are_skipped_and_moved_up(page, live):
    url, emu = live
    policy = own_jobs(emu)
    open_queue(page, url)
    names = page.locator('#job-list .queue-label')
    up = page.get_by_role('button', name='Move Run the marathon up')
    up.focus()
    page.keyboard.press('Enter')
    expect(page.locator('#queue-said')).to_have_text('Run the marathon moved up')
    expect(names).to_have_text(['Train Eevee to level 50', 'Catch Abra', 'Run the marathon', 'Get a better Kangaskhan'])
    page.keyboard.press('Enter')
    expect(names).to_have_text(['Train Eevee to level 50', 'Run the marathon', 'Catch Abra', 'Get a better Kangaskhan'])
    # The next job stands right after the one that runs, so it can go no further.
    expect(up).to_be_focused()
    expect(up).to_have_attribute('aria-disabled', 'true')
    page.get_by_role('button', name='Skip Catch Abra').click()
    expect(page.locator('#queue-said')).to_have_text('Catch Abra skipped')
    expect(names).to_have_text(['Train Eevee to level 50', 'Run the marathon', 'Get a better Kangaskhan', 'Catch Abra'])
    page.get_by_role('button', name='Skip Train Eevee to level 50').click()
    expect(page.locator('#job-list .queue-status').first).to_have_text('Stopping')
    assert not boxes(page, '#job-list > li:first-child button')
    assert [change['op'] for change in policy.steered] == [jobs.LEAD, jobs.LEAD, jobs.SKIP, jobs.SKIP]


def test_skipping_a_job_that_is_gone_says_so(page, live, expected_errors):
    url, emu = live
    policy = own_jobs(emu)
    open_queue(page, url)
    policy.jobs.ranked = policy.jobs.ranked[1:]
    expected_errors(*refused('/api/queue/jobs', 409))
    page.get_by_role('button', name='Skip Catch Abra').click()
    expect(page.locator('#queue-problem')).to_have_text(jobs.GONE)


def test_a_running_request_is_skipped_and_goes_behind_the_others(page, live):
    url, emu = live
    open_queue(page, url)
    page.get_by_role('button', name='Skip Hunt a shiny Pikachu').click()
    expect(page.locator('#queue-said')).to_have_text('Hunt a shiny Pikachu skipped')
    assert ids(emu) == order(page) == ['b', 'c', 'd', 'a'] and emu.policy.requests.queue.requests[-1].seen == 1284


def test_a_marathon_is_added_once(page, live):
    url, emu = live
    open_queue(page, url)
    page.get_by_role('button', name='Run a marathon').click()
    expect(page.locator('#queue-said')).to_have_text('The marathon is in the queue')
    last = list(emu.policy.requests)[-1]
    assert (last.kind, last.label, last.hours) == ('marathon', 'Run the marathon', None)
    expect(page.locator('.queue-row .queue-label').last).to_have_text('Run the marathon')
    assert not boxes(page, '[data-marathon]')
    emu.policy.requests.run(last.id)
    page.goto(url)
    expect(page.locator('#queue-line')).to_contain_text('Running the marathon, 4 more in the queue')


@pytest.mark.parametrize('width,height', SIZES)
def test_an_empty_queue_offers_the_marathon_too(page, game, width, height):
    open_queue(page, game[0], width, height)
    keys = boxes(page, '#queue-add .key')
    assert [key['text'] for key in keys][1] == 'Run a marathon' and len(keys) == 3
    same([key['height'] for key in keys])
    assert page.evaluate(CUT, '#up-next') == []
    picture(page, 'up-next-empty')


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_the_bots_own_jobs_follow_the_requests(page, live, width, height, look):
    url, emu = live
    policy = emu.policy
    policy.requests.run(None)
    own_jobs(emu)
    open_queue(page, url, width, height)
    theme(page, look)
    rows = page.locator('#job-list > li')
    expect(rows.locator('.queue-label')).to_have_text(
        ['Train Eevee to level 50', 'Catch Abra', 'Get a better Kangaskhan', 'Run the marathon'])
    expect(rows.locator('.queue-place')).to_have_text(['5', '6', '7', '8'])
    expect(rows.locator('.queue-by')).to_have_text(['Bot'] * 4)
    expect(rows.locator('.queue-status')).to_have_text(['Running', '', '', ''])
    assert not boxes(page, '#story-list')
    first, *keys = boxes(page, '#job-list button')
    assert len(keys) == 6
    same([box['right'] for box in (first, *keys[1::2])])
    same([box['width'] for box in keys])
    same([box['height'] for box in (first, *keys)])
    assert min(box['height'] for box in (first, *keys)) >= (44 if width <= 640 else 40)
    # The last key of every row stands in one line down the page.
    same([box['right'] for box in boxes(page, '[data-remove], #job-list [data-skip]')])
    same([box['x'] for box in boxes(page, '.queue-row .queue-place')])
    same([box['x'] for box in boxes(page, '.queue-row .queue-what')])
    assert page.evaluate(CUT, '#up-next') == []
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    picture(page, 'up-next-jobs')
    policy.now = jobs.Now()
    policy.jobs.tick(policy, emu.snapshot)
    expect(rows).to_have_count(3, timeout=9000)
    expect(rows.locator('.queue-status')).to_have_text(['', '', ''])


@pytest.mark.parametrize('width,height', SIZES)
def test_the_story_goes_first_and_alone(page, live, width, height):
    url, emu = live
    emu.policy.requests.run(None)
    emu.policy.story = {'title': jobs.CHAMPION, 'note': '3 of 8 badges'}
    open_queue(page, url, width, height)
    story = page.locator('#story-list > li')
    expect(story.locator('.queue-label')).to_have_text('Become Champion')
    expect(story.locator('.queue-status')).to_have_text('Running: 3 of 8 badges')
    assert not boxes(page, '#story-list .queue-by')
    expect(page.locator('#queue-list .queue-place')).to_have_text(['2', '3', '4', '5'])
    assert not boxes(page, '#job-list')
    assert page.evaluate(CUT, '#up-next') == []
    picture(page, 'up-next-story')


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_a_request_without_a_time_limit_shows_what_it_did_and_no_meter(page, live, width, height, look):
    url, emu = live
    requests = emu.policy.requests
    for ident in ('b', 'c', 'd'):
        requests.edit({'op': 'cancel', 'id': ident})
    held = {'hours': 72, 'spent': HOUR + 600 * 60}
    fill(requests, hunt('free', 'Hunt a shiny Magikarp', 129, hours=None, spent=52 * HOUR, seen=12840),
         hunt('met', 'Hunt a Ditto', 132, 'any', None, encounters=500, spent=600 * 60, seen=12),
         {'id': 't', 'kind': 'train', 'label': 'Train Eevee to level 50 without evolving', 'level': 47, **held,
          'target': {'key': 'k', 'level': 50, 'evolve': False}},
         {'id': 'new', 'kind': 'train', 'label': 'Train Abra to level 60', 'level': 34, 'hours': 72,
          'target': {'key': 'm', 'level': 60, 'evolve': True}},
         {'id': 'e', 'kind': 'evolve', 'label': 'Evolve Eevee into Jolteon', 'level': 34, **held,
          'target': {'key': 'n', 'into': 135, 'item': 33}})
    open_queue(page, url, width, height)
    theme(page, look)
    expect(page.locator('.queue-row .queue-note')).to_have_text([
        '3 h 12 m of 24 h, 1,284 of 9,000 seen', '52 h used, 12,840 seen', '10 m used, 12 of 500 seen',
        'Level 47 of 50, 1 h 10 m used', 'Level 34 of 60', '1 h 10 m used'])
    expect(page.locator('.queue-row .meter')).to_have_count(1)
    notes = boxes(page, '.queue-row .queue-note')
    same([box['x'] for box in notes])
    same([box['width'] for box in notes])
    if width <= 860:
        # A row without a meter leaves no room for one.
        states = boxes(page, '.queue-row .queue-status')[1:]
        assert max(note['y'] - state['bottom'] for note, state in zip(notes[1:], states)) <= 10
    assert page.evaluate(CUT, '#up-next') == []
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    picture(page, 'up-next-no-limit')


def test_a_hunt_without_a_time_limit_is_added_again_without_one(page, live):
    url, emu = live
    fill(emu.policy.requests, hunt('free', 'Hunt a shiny Magikarp', 129, hours=None, spent=2 * HOUR, seen=40))
    emu.policy.requests.edit({'op': 'cancel', 'id': 'free'})
    open_queue(page, url)
    expect(page.locator('#queue-done .queue-status').first).to_have_text('Cancelled, 2 h used, 40 seen')
    page.get_by_role('button', name='Add again: Hunt a shiny Magikarp').click()
    expect(page.locator('#queue-said')).to_have_text('Hunt a shiny Magikarp added again')
    last = list(emu.policy.requests)[-1]
    assert (last.target['species'], last.hours, last.spent) == (129, None, 0)


def test_the_keys_move_and_remove_and_add_again(page, live):
    url, emu = live
    open_queue(page, url)
    up = page.get_by_role('button', name='Move Hunt an Abra up')
    up.focus()
    page.keyboard.press('Enter')
    expect(page.locator('#queue-said')).to_have_text('Hunt an Abra moved to 2 of 4')
    page.keyboard.press('Enter')
    expect(page.locator('#queue-said')).to_have_text('Hunt an Abra moved to 1 of 4')
    assert ids(emu) == order(page) == ['c', 'a', 'b', 'd']
    # At the top the key keeps the focus and does nothing more.
    expect(up).to_be_focused()
    assert up.get_attribute('aria-disabled') == 'true'
    page.keyboard.press('Enter')
    page.get_by_role('button', name=f'Move {LONG} down').click()
    expect(page.locator('#queue-said')).to_have_text(f'{LONG} moved to 4 of 4')
    assert ids(emu) == ['c', 'a', 'd', 'b']
    page.get_by_role('button', name='Remove Hunt a Ditto').click()
    expect(page.locator('#queue-said')).to_have_text('Hunt a Ditto removed')
    expect(page.locator('#up-next-heading')).to_be_focused()
    assert ids(emu) == order(page) == ['c', 'a', 'b']
    page.get_by_role('button', name='Add again: Hunt a Ditto').click()
    expect(page.locator('#queue-said')).to_have_text('Hunt a Ditto added again')
    last = list(emu.policy.requests)[-1]
    assert (last.target['species'], last.hours, last.spent) == (132, 72, 0)
    expect(page.locator('.queue-row .queue-label').last).to_have_text('Hunt a Ditto')


def test_the_running_request_keeps_its_place_and_a_waiting_one_cannot_pass_it(page, live):
    url, emu = live
    emu.policy.requests.edit({'op': 'move', 'id': 'b', 'place': 0})
    open_queue(page, url)
    assert (ids(emu), order(page)) == (['b', 'a', 'c', 'd'], ['a', 'b', 'c', 'd'])
    assert not boxes(page, '[data-id="a"] [data-move]') and len(boxes(page, '[data-skip]')) == 1
    assert page.get_by_role('button', name=f'Move {LONG} up').get_attribute('aria-disabled') == 'true'
    assert len(boxes(page, '.queue-grip i')) == 4
    expect(page.locator('[data-id="a"] .queue-grip')).to_have_css('visibility', 'hidden')
    x, y = grip(page, 'b')
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y - 200, steps=4)
    expect(page.locator('.queue-row .queue-place')).to_have_text(['1', '2', '3', '4'])
    page.mouse.up()
    assert order(page) == ['a', 'b', 'c', 'd']
    # The server follows the order on the page before it takes a place in it.
    page.get_by_role('button', name='Move Hunt an Abra up').click()
    expect(page.locator('#queue-said')).to_have_text('Hunt an Abra moved to 2 of 4')
    assert ids(emu) == order(page) == ['a', 'c', 'b', 'd']


def test_two_quick_moves_both_count(page, live):
    url, emu = live
    open_queue(page, url)
    page.get_by_role('button', name='Move Hunt a Ditto up').evaluate('button => { button.click(); button.click(); button.click() }')
    expect(page.locator('#queue-said')).to_have_text('Hunt a Ditto moved to 1 of 4')
    page.wait_for_function('() => document.querySelector("#queue-list > li").dataset.id === "d"')
    assert ids(emu) == order(page) == ['d', 'a', 'b', 'c']


def grip(page, ident):
    box = page.locator(f'[data-id="{ident}"] .queue-grip').bounding_box()
    return box['x'] + box['width'] / 2, box['y'] + box['height'] / 2


def test_a_row_is_dragged_with_the_mouse_and_the_poll_waits(page, live):
    url, emu = live
    open_queue(page, url)
    page.locator('#queue-list').scroll_into_view_if_needed()
    x, y = grip(page, 'b')
    _, end = grip(page, 'c')
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y + 20)
    # A request ends and a poll arrives while the row is held.
    emu.policy.requests.wait('d', 'Later')
    page.evaluate('() => refreshState()')
    page.mouse.move(x, end + 6, steps=6)
    assert page.locator('[data-id="b"]').evaluate('row => row.classList.contains("is-dragged")')
    expect(page.locator('.queue-row .queue-place')).to_have_text(['1', '3', '2', '4'])
    assert 'Later' not in page.locator('#queue-list').inner_text()
    picture(page, 'up-next-drag')
    page.mouse.up()
    expect(page.locator('#queue-said')).to_have_text(f'{LONG} moved to 3 of 4')
    assert ids(emu) == order(page) == ['a', 'c', 'b', 'd']
    expect(page.locator('[data-id="d"] .queue-status')).to_have_text('Waiting: Later')
    assert page.eval_on_selector_all('.queue-row', 'rows => rows.every(row => !row.style.transform)')
    # Escape puts a held row back.
    x, y = grip(page, 'd')
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y - 150, steps=4)
    page.keyboard.press('Escape')
    page.mouse.up()
    assert ids(emu) == order(page) == ['a', 'c', 'b', 'd']


@pytest.mark.parametrize('ident,other,place', [('b', 'd', 4), ('c', 'a', 1), ('c', 'd', 4), ('d', 'a', 1)])
def test_a_row_of_any_height_reaches_both_ends(page, live, ident, other, place):
    url, _ = live
    open_queue(page, url, 320, 1100)
    page.locator('#queue-list').scroll_into_view_if_needed()
    x, y = grip(page, ident)
    box = page.locator(f'[data-id="{other}"]').bounding_box()
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, box['y'] + (2 if place == 1 else box['height'] - 2), steps=8)
    page.mouse.up()
    expect(page.locator('#queue-said')).to_contain_text(f'moved to {place} of 4')


def test_a_row_is_dragged_by_touch_without_scrolling_the_page(browser, live):
    url, emu = live
    context = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True)
    page = context.new_page()
    page.goto(url + '/queue')
    page.locator('.queue-row').first.wait_for()
    page.locator('.queue-row').nth(2).scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    session = context.new_cdp_session(page)
    x, y = grip(page, 'b')
    _, end = grip(page, 'c')
    before = page.evaluate('scrollY')

    def touch(kind, *points):
        session.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [{'x': px, 'y': py} for px, py in points]})
    touch('touchStart', (x, y))
    for step in range(1, 9):
        touch('touchMove', (x, y + (end - y + 8) * step / 8))
    assert abs(page.evaluate('scrollY') - before) < 60
    touch('touchEnd')
    page.wait_for_function('() => document.querySelector("#queue-said").textContent !== ""')
    assert ids(emu) == ['a', 'c', 'b', 'd']
    context.close()


def test_a_poll_redraws_nothing_that_did_not_change(page, live):
    url, emu = live
    open_queue(page, url)
    page.get_by_role('button', name='Move Hunt an Abra down').focus()
    page.evaluate('''() => { window.changes = []
      new MutationObserver(found => window.changes.push(...found.map(one => one.type + ' ' + (one.target.className || one.target.nodeName))))
        .observe(document.querySelector('#up-next'), {subtree: true, childList: true, attributes: true, characterData: true}) }''')
    page.evaluate('() => refreshState()')
    page.wait_for_timeout(100)
    assert page.evaluate('() => window.changes') == []
    emu.policy.requests.queue = record.charge(emu.policy.requests.queue, 'a', frames=HOUR, seen=1)
    page.evaluate('() => refreshState()')
    expect(page.locator('[data-id="a"] .queue-note')).to_have_text('4 h 12 m of 24 h, 1,285 of 9,000 seen')
    expect(page.get_by_role('button', name='Move Hunt an Abra down')).to_be_focused()


def test_a_move_of_an_older_queue_shows_the_new_one_and_says_so(page, live, expected_errors):
    url, emu = live
    open_queue(page, url)
    # No poll brings the newer queue first.
    page.route('**/api/state*', lambda route: None)
    emu.policy.requests.edit({'op': 'cancel', 'id': 'b'})
    expected_errors(*refused('/api/queue', 409))
    page.get_by_role('button', name='Move Hunt a Ditto up').click()
    expect(page.locator('#queue-problem')).to_have_text(record.STALE)
    assert order(page) == ids(emu) == ['a', 'c', 'd']


@pytest.mark.parametrize('width,height', SIZES)
def test_people_who_cannot_edit_see_the_queue_without_its_keys(page, live, width, height, monkeypatch):
    url, _ = live
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    open_queue(page, url, width, height)
    assert len(boxes(page, '.queue-row')) == 4 and len(boxes(page, '.queue-ended')) == 3
    assert not boxes(page, '#up-next button') and not boxes(page, '.queue-grip')
    assert page.evaluate(CUT, '#up-next') == []
    same([box['x'] for box in boxes(page, '.queue-row .meter')])
    picture(page, 'up-next-viewer')


@pytest.mark.parametrize('look', THEMES)
@pytest.mark.parametrize('width,height', SIZES)
def test_an_empty_queue_leads_to_the_pages_that_add_to_it(page, game, width, height, look):
    url = game[0]
    open_queue(page, url, width, height)
    theme(page, look)
    expect(page.locator('#queue-empty p')).to_have_text('Nothing is queued.')
    assert not boxes(page, '#queue-list') and not boxes(page, '#queue-ended') and not boxes(page, '#queue-more')
    links = page.locator('#queue-add a')
    expect(links).to_have_text(['Hunt from the Pokédex', 'Train or evolve from the PC'])
    assert [href.removeprefix(url) for href in links.evaluate_all('links => links.map(link => link.href)')] == ['/pokedex', '/pc']
    if width <= 640:
        same([box['width'] for box in boxes(page, '#queue-add a')])
        assert min(box['height'] for box in boxes(page, '#queue-add a')) >= 44
    assert page.evaluate(CUT, '#up-next') == []
    picture(page, 'up-next-empty')


def test_an_empty_queue_offers_nothing_to_people_who_cannot_edit(page, game, monkeypatch):
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    open_queue(page, game[0])
    expect(page.locator('#queue-empty')).to_have_text('Nothing is queued.', use_inner_text=True)
    assert not boxes(page, '#queue-add')
