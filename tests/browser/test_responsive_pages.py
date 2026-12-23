"""Exercise intermediate window sizes as well as phone and desktop layouts."""
from dataclasses import replace

import pytest

from conftest import resize
from test_flows import expect
from test_pokedex_panel import portraits


WIDTHS = [320, 390, 640, 641, 800, 860, 861, 1000, 1100, 1101, 1280, 1600]


def test_pc_uses_available_width_in_both_views(page, game):
    url, store, emu, _ = game
    portraits(store)
    residents = tuple(replace(emu.snapshot.stored_details[0], position=i, nick=f'PARTNER{i:02}') for i in range(20))
    emu.snapshot = replace(emu.snapshot, stored_details=residents,
                           stored_pokemon=tuple((p.box, p.species, p.level, p.nick) for p in residents),
                           box_counts=(20,) + (0,) * 11)
    page.goto(url + '/pc?scope=all')
    cards = page.locator('#pc-grid .pc-mon')
    expect(cards).to_have_count(21)
    workspace = {}
    for width in WIDTHS:
        resize(page, width, 900)
        grid = page.locator('#pc-grid').bounding_box()
        workspace[width] = page.locator('#pc-workspace').bounding_box()['width']
        assert grid['width'] == pytest.approx(workspace[width], abs=1), width
        boxes = cards.evaluate_all('(cards) => cards.map(card => card.getBoundingClientRect().toJSON())')
        first_row = [box for box in boxes if abs(box['y'] - boxes[0]['y']) < 1]
        # A readable horizontal card needs 280 pixels, with an 8 pixel gap.
        expected_columns = max(1, int((grid['width'] + 8) // 288))
        assert len(first_row) == expected_columns, width
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        assert cards.evaluate_all('(cards) => cards.every(card => card.scrollWidth <= card.clientWidth)'), width
        cards.first.click()
        expect(page.locator('#pc-detail')).to_be_visible()
        assert page.locator('#pc-detail').evaluate('(node) => node.scrollWidth <= node.clientWidth'), width
        page.keyboard.press('Escape')
        expect(page.locator('#pc-detail')).to_be_hidden()
    page.goto(url + '/pc?scope=box&box=1')
    expect(cards).to_have_count(20)
    for width in WIDTHS:
        resize(page, width, 900)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        assert cards.evaluate_all('(cards) => cards.every(card => card.scrollWidth <= card.clientWidth)'), width
    page.get_by_role('button', name='All Pokémon', exact=True).click()
    expect(cards).to_have_count(21)
    for width in WIDTHS:
        resize(page, width, 900)
        assert page.locator('#pc-grid').bounding_box()['width'] == pytest.approx(workspace[width], abs=1), width


@pytest.mark.parametrize('path', ['/', '/stats'])
@pytest.mark.parametrize('width', [320, 390])
def test_phone_tab_strip_sits_in_the_page_gutter_and_starts_on_a_whole_tab(page, game, width, path):
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(game[0] + path)
    expect(page.get_by_role('heading', level=1)).to_be_visible()
    strip = page.locator('.rail nav[aria-label="Main navigation"]').evaluate('''nav => {
      const box = nav.getBoundingClientRect(), tabs = [...nav.children].map(tab => tab.getBoundingClientRect())
      const shown = tabs.filter(tab => tab.right > box.left + 1 && tab.left < box.right - 1)
      const main = document.querySelector('main'), gutter = getComputedStyle(main)
      return {left: box.left, right: box.right, pad: parseFloat(getComputedStyle(nav).paddingLeft),
              content: [main.getBoundingClientRect().left + parseFloat(gutter.paddingLeft),
                        main.getBoundingClientRect().right - parseFloat(gutter.paddingRight)],
              first: shown[0].left, current: nav.querySelector('[aria-current]').getBoundingClientRect().toJSON()}
    }''')
    # The strip lines up with the page content under it, inside the 16px gutter on both sides.
    assert strip['left'] == pytest.approx(16, abs=0.5)
    assert [strip['left'], strip['right']] == pytest.approx(strip['content'], abs=0.5)
    # It starts flush on a whole tab, with no padding before it, and the current tab is in view.
    assert strip['pad'] == 0
    assert strip['first'] == pytest.approx(strip['left'], abs=0.5)
    assert strip['left'] - 1 <= strip['current']['left'] and strip['current']['right'] <= strip['right'] + 1


def _live_keys(page):
    return page.evaluate('''() => {
      const deck = document.querySelector('.deck.controls')
      const edge = deck.getBoundingClientRect()
      // The speed key is its label: the word Speed beside the select.
      const keys = [...deck.querySelectorAll('.key, .live-speed')].filter(el => el.offsetParent)
        .map(el => {
          const box = el.getBoundingClientRect()
          let clipped = el.scrollWidth > el.clientWidth + 1
          if (el.classList.contains('live-speed')) {
            const select = el.querySelector('select')
            clipped = clipped || select.scrollWidth > select.clientWidth + 1
          } else {
            const range = document.createRange()
            range.selectNodeContents(el)
            clipped = clipped || range.getClientRects().length > 1
          }
          return {id: el.id, top: box.top, left: box.left, right: box.right,
                  width: box.width, height: box.height, clipped}
        })
      return {keys, left: edge.left, right: edge.right, wide: deck.scrollWidth > deck.clientWidth}
    }''')


def test_live_controls_are_equal_keys_on_desktop(page, game):
    page.goto(game[0])
    expect(page.locator('#take-control')).to_be_visible()
    for width in [1024, 1280, 1920]:
        resize(page, width, 900)
        keys = _live_keys(page)['keys']
        rows = {round(k['top']) for k in keys}
        # Five keys share one row. The standalone page's sixth (Download .sav) makes it 3 x 2.
        assert len(rows) == (1 if len(keys) == 5 else 2), width
        assert max(k['width'] for k in keys) - min(k['width'] for k in keys) <= 1, width
        assert not any(k['clipped'] for k in keys), width


def test_live_controls_are_an_even_grid_that_never_clips(page, game):
    page.goto(game[0])
    expect(page.locator('#take-control')).to_be_visible()
    for labels in ['first', 'other']:
        for width in [320, 390, 480, 640, 700, 768, 820]:
            resize(page, width, 900)
            state = (width, labels)
            if labels == 'other':
                # The other runtime labels each key can show. Set at every width, as a status poll resets them.
                page.evaluate("""() => {
                  document.querySelector('#take-control').textContent = 'Let AI play'
                  document.querySelector('#pause').textContent = 'Resume'
                  document.querySelector('#sound').textContent = 'Sound: On'
                }""")
            deck = _live_keys(page)
            keys = deck['keys']
            assert {round(k['height']) for k in keys} == {44}, state
            assert not any(k['clipped'] for k in keys), (state, [k['id'] for k in keys if k['clipped']])
            assert all(k['left'] >= deck['left'] - 1 and k['right'] <= deck['right'] + 1 for k in keys), state
            rows = {}
            for k in keys:
                rows.setdefault(round(k['top']), []).append(k)
            # Every row fills the same span: no ragged or offset rows.
            left, right = min(k['left'] for k in keys), max(k['right'] for k in keys)
            assert all(abs(min(k['left'] for k in row) - left) <= 1 and abs(max(k['right'] for k in row) - right) <= 1
                       for row in rows.values()), state
            assert not deck['wide'], state
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), state


def test_game_screen_scales_by_whole_pixels(page, game):
    page.goto(game[0])
    expect(page.locator('#screen')).to_be_visible()
    for width, height in [(360, 800), (390, 844), (640, 900), (768, 1024), (1024, 768), (1100, 900), (1280, 900),
                          (1600, 900), (844, 390)]:
        resize(page, width, height)
        box = page.evaluate('''() => {
          const well = document.querySelector('#screen').getBoundingClientRect()
          const picture = document.querySelector('#screen img').getBoundingClientRect()
          const rail = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--rail-h')) || 0
          return {well: well.width, width: picture.width, height: picture.height, rail}
        }''')
        size = (width, height, box)
        assert box['height'] == pytest.approx(box['width'] * 144 / 160, abs=1), size
        if box['well'] >= 320:
            # From 2x up the picture is a whole multiple of 160x144, never a blurry 3.5x.
            assert box['width'] % 160 == pytest.approx(0, abs=0.5), size
        else:
            assert box['width'] == pytest.approx(box['well'], abs=1), size
        if height < 500:
            # A phone on its side pins only the tab strip and the whole picture fits under it.
            assert box['rail'] <= 60, size
            assert box['height'] + box['rail'] <= height, size
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), size


@pytest.mark.parametrize('width', [641, 768, 1024, 1099])
def test_pc_summary_readings_share_one_row(page, game, width):
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(game[0] + '/pc')
    expect(page.locator('#pc-total')).to_be_visible()
    tops = page.locator('.pc-summary .stat').evaluate_all('(stats) => stats.map(stat => Math.round(stat.getBoundingClientRect().top))')
    assert len(tops) == 2 and tops[0] == tops[1]

