"""Every selector uses the house style: page switches are the Journal's .filters, in-panel toggles the PC's .segmented."""
from pathlib import Path

import pytest

from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from conftest import serve, serve_screens

SHOTS = Path('/tmp/pokesim-house-switches')

# The type and paint of a group's keys, its box, and the box of the column it sits in.
MEASURE = """(selector) => {
  const group = document.querySelector(selector)
  const keys = [...group.querySelectorAll('button, a')].filter(key => !key.hidden)
  const on = keys.find(key => key.getAttribute('aria-current') === 'page' || key.getAttribute('aria-pressed') === 'true')
  const off = keys.find(key => key !== on)
  const type = el => { const s = getComputedStyle(el); return [s.fontFamily, s.fontSize, s.letterSpacing, s.textTransform] }
  const paint = el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor, s.boxShadow] }
  const box = el => { const r = el.getBoundingClientRect(); return {x: Math.round(r.x), right: Math.round(r.right), width: Math.round(r.width), height: Math.round(r.height)} }
  const column = document.querySelector('main').getBoundingClientRect()
  const style = getComputedStyle(document.querySelector('main'))
  return {
    classes: [...group.classList], type: [...new Set(keys.map(key => JSON.stringify(type(key))))],
    on: paint(on), off: paint(off), box: box(group), key: box(keys[0]),
    column: {x: Math.round(column.x + parseFloat(style.paddingLeft)), right: Math.round(column.right - parseFloat(style.paddingRight))},
    odd: document.querySelectorAll('.stats-key, .stats-keys').length,
  }
}"""


def measure(page, url, selector, theme):
    page.goto(url)
    page.get_by_role('button', name=theme, exact=True).click()
    # The theme change fades the keys' colours; read them once it has finished.
    page.wait_for_function('() => document.fonts.status === "loaded" && !document.getAnimations().some(a => a instanceof CSSTransition)')
    return page.evaluate(MEASURE, selector)


def shoot(page, name, width, theme):
    SHOTS.mkdir(exist_ok=True)
    page.evaluate('window.scrollTo(0, 0)')
    # The theme click leaves the pointer low on the page; after the scroll it would hover a card.
    page.mouse.move(0, 0)
    page.screenshot(path=str(SHOTS / f'{name}-{width}-{theme.lower()}.png'), animations='disabled')


def check_switch(seen, journal, width):
    # The Journal's own component, in its type and its pressed and plain paint.
    assert 'filters' in seen['classes']
    assert seen['type'] == journal['type']
    assert (seen['on'], seen['off']) == (journal['on'], journal['off'])
    assert seen['key']['height'] == journal['key']['height']
    assert seen['odd'] == 0
    # The same place: against the column's right edge on a laptop, across the column on a phone.
    assert seen['box']['right'] == seen['column']['right']
    if width < 640:
        assert (seen['box']['x'], seen['box']['right']) == (seen['column']['x'], seen['column']['right'])


@pytest.mark.parametrize('width,theme', [(1440, 'Light'), (390, 'Dark')])
def test_game_page_switches_and_toggles_use_the_house_components(page, game, width, theme):
    url = game[0]
    page.set_viewport_size({'width': width, 'height': 900})
    journal = measure(page, url + '/journal', '.journal-filters', theme)
    assert journal['box']['right'] == journal['column']['right']
    shoot(page, 'journal', width, theme)
    pc = measure(page, url + '/pc', '.view-switch', theme)
    for name, path in [('stats-overview', '/stats'), ('stats-pokemon', '/stats/pokemon'), ('stats-items', '/stats/items')]:
        check_switch(measure(page, url + path, 'nav[aria-label="Stats pages"]', theme), journal, width)
        shoot(page, name, width, theme)
        toggles = ['#recent-period', '#history-period'] if path == '/stats' else ['#ledger-order']
        for toggle in toggles:
            seen = page.evaluate(MEASURE, toggle)
            assert 'segmented' in seen['classes'], toggle
            assert (seen['type'], seen['on'], seen['off']) == (pc['type'], pc['on'], pc['off']), toggle
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width,theme', [(1440, 'Light'), (390, 'Dark')])
def test_library_view_switch_is_the_journal_filter_in_the_same_place(page, game, tmp_path, monkeypatch, width, theme):
    page.set_viewport_size({'width': width, 'height': 900})
    journal = measure(page, game[0] + '/journal', '.journal-filters', theme)

    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        for name in ('Red Sprout', 'Quiet Cove'):
            manager.registry.create(name, 'fixture', {}, identifier())
        return create_app(manager)
    serve_screens(page)
    with serve(factory) as url:
        check_switch(measure(page, url, 'nav[aria-label="Library view"]', theme), journal, width)
        shoot(page, 'library', width, theme)
