"""A poll changes only the cards that changed. Every other card stays the same node on the page."""
import json
import re

import pytest
from test_flows import expect

# A card drawn anew has no tag.
WATCH = """selector => {
  const grid = document.querySelector(selector)
  for (const card of grid.children) card.tagged = true
  window.lowest = grid.children.length
  new MutationObserver(() => { window.lowest = Math.min(window.lowest, grid.children.length) }).observe(grid, {childList: true})
}"""
REDRAWN = "selector => [...document.querySelector(selector).children].filter(card => !card.tagged).length"


def full_pc(page, polls, change):
    """Answer each PC poll with 90 boxed Pokémon. `change` edits them once `polls` holds something."""
    def answer(route):
        response = route.fetch()
        status = response.json()
        first = status['storage']['pokemon'][0]
        mons = [{**first, 'nick': f'MON{index}', 'box': 1 + index // 20, 'position': 1 + index % 20,
                 'battle_power': 5000 - index, 'trade_key': f'key-{index}'} for index in range(90)]
        if polls:
            change(mons)
        status['party'] = []
        status['storage'] = {**status['storage'], 'pokemon': mons}
        route.fulfill(response=response, body=json.dumps(status))
    page.route(re.compile(r'/api/pokedex/status\?view=pc'), answer)
    # The server does not have these Pokémon, so it has no requests to offer for them.
    page.route('**/api/queue/options?*', lambda route: route.fulfill(json={'offered': False, 'queued': None}))


def rename(mons):
    mons[50]['nick'] = 'CHANGED'


def pass_everyone(mons):
    mons[70]['battle_power'] = 9000


def catch_one(mons):
    mons.append({**mons[0], 'nick': 'CHANGED', 'box': 5, 'position': 11, 'battle_power': 4990.5, 'trade_key': 'key-new'})


def release_one(mons):
    del mons[89]


@pytest.mark.parametrize('change, count, redrawn', [
    (rename, 90, 1), (pass_everyone, 90, 1), (catch_one, 91, 1), (release_one, 89, 0)])
def test_a_poll_redraws_only_the_changed_pc_cards(page, game, change, count, redrawn):
    polls = []
    full_pc(page, polls, change)
    page.clock.install()
    page.goto(game[0] + '/pc?scope=all')
    cards = page.locator('#pc-grid [data-mon]')
    page.clock.run_for(1000)
    expect(cards).to_have_count(90)
    page.evaluate(WATCH, '#pc-grid')
    page.evaluate("""() => { const card = document.querySelectorAll('#pc-grid [data-mon]')[60]
      card.scrollIntoView({block: 'center'}); card.focus() }""")
    focused = page.evaluate("document.activeElement.querySelector('.pc-name').textContent")
    polls.append(True)
    page.clock.run_for(6000)
    if redrawn:
        expect(page.locator('#pc-grid')).to_contain_text('CHANGED' if change is not pass_everyone else '9,000')
    expect(cards).to_have_count(count)
    assert page.evaluate(REDRAWN, '#pc-grid') == redrawn
    assert page.evaluate('window.lowest') >= 89
    assert page.evaluate("document.activeElement.querySelector('.pc-name')?.textContent") == focused
    if change is pass_everyone:
        expect(cards.first).to_contain_text('MON70')
        cards.first.click()
        expect(page.locator('#pc-detail-body')).to_contain_text('MON70')


def test_a_poll_that_reorders_and_changes_the_focused_card_keeps_focus_on_it(page, game):
    polls = []
    full_pc(page, polls, pass_everyone)
    page.clock.install()
    page.goto(game[0] + '/pc?scope=all')
    page.clock.run_for(1000)
    page.locator('#pc-grid [data-mon]', has_text='MON70').focus()
    polls.append(True)
    page.clock.run_for(6000)
    expect(page.locator('#pc-grid [data-mon]').first).to_contain_text('MON70')
    expect(page.locator('#pc-grid [data-mon]').first).to_be_focused()


def test_a_poll_redraws_only_the_changed_pokedex_cards(page, game):
    polls = []

    def answer(route):
        response = route.fetch()
        status = response.json()
        if polls:
            status['seen'] = sorted({*status.get('seen', []), 100})
        route.fulfill(response=response, body=json.dumps(status))

    page.route(re.compile(r'/api/pokedex/status(\?|$)'), answer)
    page.clock.install()
    page.goto(game[0] + '/pokedex')
    page.clock.run_for(1000)
    cards = page.locator('#grid .dex-card')
    expect(cards).to_have_count(151)
    page.evaluate(WATCH, '#grid')
    polls.append(True)
    page.clock.run_for(13000)
    expect(page.locator('#grid .dex-card[data-dex="100"]')).to_have_class(re.compile('seen'))
    assert page.evaluate(REDRAWN, '#grid') == 1
    assert page.evaluate('window.lowest') == 151


def test_a_poll_leaves_an_open_popup_and_its_typed_text_alone(page, game):
    polls = [True]

    def only_copy(mons):
        mons[0]['pc_value'] = {'text': 'Its DVs are common', 'place': 'Stays: only copy', 'reason': 'Only copy', 'next': None}
        mons[1]['nick'] = 'OTHER'
        if len(polls) > 1:
            mons[0]['nick'] = 'CHANGED'

    page.set_viewport_size({'width': 900, 'height': 420})
    full_pc(page, polls, only_copy)
    page.clock.install()
    page.goto(game[0] + '/pc?box=1')
    page.clock.run_for(1000)
    page.locator('#pc-grid [data-mon]').first.click()
    page.locator('#pc-release-name').fill('half a na')
    page.locator('#pc-close').focus()
    page.evaluate("""() => { document.querySelector('#pc-detail-body').firstElementChild.tagged = true
      document.querySelector('#pc-detail').scrollTop = 60 }""")
    top = page.evaluate("document.querySelector('#pc-detail').scrollTop")
    page.clock.run_for(6000)
    assert page.evaluate("document.querySelector('#pc-detail-body').firstElementChild.tagged")
    polls.append(True)
    page.clock.run_for(6000)
    expect(page.locator('#pc-detail-body')).to_contain_text('CHANGED')
    expect(page.locator('#pc-release-name')).to_have_value('half a na')
    assert page.evaluate("document.querySelector('#pc-detail').scrollTop") == top
