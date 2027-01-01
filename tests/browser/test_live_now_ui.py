"""Beside the plan the Live page shows the last achievement, and says "Now" only when the game does not play normally."""
import json
import os
from pathlib import Path

import pytest
from test_flows import expect

LAST = {'id': 7, 'title': 'KETTLECREW grew to level 88', 'ts': 0, 'age_seconds': 190}
NORMAL = {'state': 'exploring', 'quiet_game_minutes': 0, 'last_achievement': LAST}


@pytest.fixture
def show(page, game):
    """Open the Live page with ``progress`` and ``paused`` in each state it reads."""
    def opened(progress, paused=False, following=True):
        def answer(route):
            response = route.fetch()
            state = {**response.json(), 'progress': progress, 'paused': paused,
                     'strategy': {'objective': {'key': 'train', 'title': 'Train ONIX to level 100', 'since': 0},
                                  'reason': 'Win battles in Mt. Moon',
                                  'next': {'title': 'Get a better copy of Pikachu'} if following else None}}
            route.fulfill(response=response, body=json.dumps(state))
        page.unroute('**/api/state*')
        page.route('**/api/state*', answer)
        page.goto(game[0])
        expect(page.locator('#strategy-panel')).to_be_visible()
        return page.locator('.plan-state')
    return opened


def test_a_game_that_plays_normally_shows_only_its_last_achievement(show):
    for state in ('exploring', 'making_progress'):
        field = show({**NORMAL, 'state': state})
        expect(field.locator('#progress-heading')).to_have_text('Last achievement')
        expect(field.locator('#progress-state')).to_have_text('KETTLECREW grew to level 88')
        expect(field.locator('#achievement-age')).to_have_text('3m ago')
        expect(field.locator('.lamp')).to_be_hidden()
        expect(field.locator('#last-achievement')).to_be_hidden()


@pytest.mark.parametrize('state, paused, words, lamp', [
    ('exploring', True, 'Paused', 'ok'), ('waiting', False, 'Waiting', 'ok'), ('recovering', False, 'Recovering', 'warn'),
    ('stalled', False, 'Stuck?', 'warn')])
def test_a_game_that_does_not_says_why(show, state, paused, words, lamp):
    field = show({**NORMAL, 'state': state}, paused)
    expect(field.locator('#progress-heading')).to_have_text('Now')
    expect(field.locator('#progress-state')).to_have_text(words)
    expect(field.locator('.lamp')).to_have_attribute('data-on', lamp)
    expect(field.locator('#last-achievement')).to_have_text('Last achievement: KETTLECREW grew to level 88')
    expect(field.locator('#achievement-age')).to_have_text('3m ago')
    expect(show({**NORMAL, 'state': state, 'last_achievement': None}, paused).locator('#achievement-age')).to_be_hidden()


@pytest.mark.parametrize('width', [1280, 390])
def test_a_game_with_no_achievement_leaves_the_field_out(show, page, width):
    page.set_viewport_size({'width': width, 'height': 900})
    for following in (True, False):
        expect(show({**NORMAL, 'last_achievement': None}, following=following)).to_be_hidden()
        panel = page.locator('#strategy-panel').bounding_box()
        shown = [box for box in (page.locator(name).bounding_box() for name in ('.plan-now', '.plan-next')) if box]
        assert max(box['x'] + box['width'] for box in shown) >= panel['x'] + panel['width'] - 4


@pytest.mark.skipif('POKESIM_NOW_SHOTS' not in os.environ, reason='writes pictures for a reader')
def test_pictures(show, page):
    folder = Path(os.environ['POKESIM_NOW_SHOTS'])
    for name, width in (('full', 1280), ('phone', 390)):
        page.set_viewport_size({'width': width, 'height': 900})
        for case, state, paused in (('normal', 'exploring', False), ('paused', 'exploring', True), ('stuck', 'stalled', False)):
            show({**NORMAL, 'state': state}, paused)
            page.wait_for_timeout(400)
            page.locator('#strategy-panel').screenshot(path=folder / f'{case}-{name}.png')
            page.screenshot(path=folder / f'{case}-{name}-page.png', full_page=True)
