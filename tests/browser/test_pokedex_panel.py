"""The Pokédex on the Bench Instrument panel: no sideways scroll, whole-pixel
portraits, discrete stat meters, and an entry popup that fits the screen."""
import re

from PIL import Image
import pytest

from test_flows import expect


def portraits(store):
    folder = store.dir / 'sprites'
    folder.mkdir(parents=True, exist_ok=True)
    for dex in range(1, 13):
        # A 96px pack: 56px of art centred on the canvas, like the common packs.
        pack = Image.new('RGBA', (96, 96))
        pack.paste(Image.new('RGBA', (40, 48), (40, 120, 60, 255)), (28, 24))
        pack.save(folder / f'{dex}.png')


@pytest.mark.parametrize('width', [1440, 800, 320])
def test_pokedex_panel_fits_and_scales_portraits(page, game, width):
    url, store, _, _ = game
    portraits(store)
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/pokedex')
    expect(page.locator('.dex-card')).to_have_count(151)
    page.wait_for_function("() => document.querySelector('.dex-card[data-dex=\"1\"] .plate img').style.width !== ''")
    # A padded pack is scaled as the 56px picture inside it, by a whole number.
    scale = page.evaluate("(() => { const i = document.querySelector('.dex-card[data-dex=\"1\"] .plate img'); return parseFloat(i.style.width) / i.naturalWidth })()")
    assert scale == 2
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    expect(page.locator('#sum-owned .unit')).to_have_text('/151')

    page.locator('.dex-card[data-dex="1"]').click()
    expect(page.locator('#detail')).to_be_visible()
    expect(page.locator('#close-detail')).to_be_focused()
    rows = page.locator('#detail-body .stat-row')
    expect(rows.first.locator('.meter i')).to_have_count(19)
    starts = page.evaluate("[...document.querySelectorAll('#detail-body .stat-row .meter')].map(m => Math.round(m.getBoundingClientRect().left))")
    assert len(set(starts)) == 1
    portrait = page.evaluate("(() => { const i = document.querySelector('#detail .plate--bay img'); return parseFloat(i.style.width) / i.naturalWidth })()")
    assert portrait == 2
    box = page.locator('#detail').bounding_box()
    # A centered popup, with the same space left and right beside the page's 15 pixel scrollbar.
    assert box['x'] >= 0 and abs(width - box['width'] - 2 * box['x']) <= 16
    assert page.evaluate("document.querySelector('#detail').scrollWidth <= document.querySelector('#detail').clientWidth")
    page.keyboard.press('ArrowRight')
    expect(page.locator('#detail-name')).to_have_text('Ivysaur')
    page.keyboard.press('Escape')
    expect(page.locator('#detail')).to_be_hidden()


@pytest.mark.parametrize('width', [1440, 390])
def test_scrolled_content_never_shows_between_the_rail_and_what_is_pinned_under_it(page, game, width):
    url, _, _, _ = game

    def with_breadcrumb(route):
        # A Library adventure page opens its rail with the breadcrumb, which this server omits.
        body = route.fetch().text().replace('<nav aria-label="Main navigation">',
            '<nav class="breadcrumb" aria-label="Breadcrumb"><a href="/">Library</a>'
            '<span class="adventure-switch"><select aria-label="Switch adventure"><option>Red</option>'
            '</select></span></nav><nav aria-label="Main navigation">', 1)
        route.fulfill(body=body, content_type='text/html')

    page.route('**/pokedex', with_breadcrumb)
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(url + '/pokedex')
    expect(page.locator('.dex-card')).to_have_count(151)
    page.evaluate('window.scrollTo(0, 2400)')
    rail = page.locator('.rail').bounding_box()
    if width < 640:
        # A phone pins only the tab strip. The game page's first nav is the Library
        # breadcrumb, which was measured instead, so all three rows stayed pinned.
        tabs = page.locator('.rail nav:not(.breadcrumb)').bounding_box()
        assert rail['y'] < 0 and abs(tabs['y']) < 2
    else:
        # The filter strip sits on the rail's lip, with no gap for cards to show through.
        filters = page.locator('.filters').bounding_box()
        assert filters['y'] - (rail['y'] + rail['height']) <= 4


def test_where_to_look_shows_the_detail_of_a_gift_or_prize(page, game):
    # Gold, Silver and Crystal list gifts and prizes with a detail line, such as the coin price.
    url, _, _, _ = game

    def with_prize(route):
        body = route.fetch().json()
        body['entries'][1]['locations'] = [{'map': 2835, 'map_name': 'Goldenrod Game Corner', 'method': 'prize',
                                            'method_label': 'Game Corner prize', 'level_range': None,
                                            'detail': '100 coins'}]
        route.fulfill(json=body)

    page.route(re.compile(r'/api/pokedex(\?|$)'), with_prize)
    page.goto(url + '/pokedex')
    page.locator('.dex-card[data-dex="2"]').click()
    place = page.locator('#detail .place-list:not(.source-list) li')
    expect(place).to_have_count(1)
    expect(place).to_contain_text('Goldenrod Game Corner')
    expect(place.locator('small')).to_have_text('100 coins')
    expect(page.locator('#detail').get_by_role('link', name='Serebii')).to_have_attribute(
        'href', 'https://www.serebii.net/pokedex/002.shtml')


def test_the_entry_leaves_no_empty_column(page, game):
    url, _, _, _ = game
    page.set_viewport_size({'width': 1440, 'height': 1000})
    layout = """() => {
        const grid = document.querySelector('#detail-body .pc-detail-grid')
        const columns = [...grid.querySelectorAll('.dex-column')]
        const body = document.querySelector('.pc-card-base .dex-card-body')
        return {ends: columns.map(column => column.lastElementChild.getBoundingClientRect().bottom),
            tops: columns.map(column => column.getBoundingClientRect().top),
            loose: [...grid.children].filter(card => !card.matches('.dex-column'))
                .map(card => grid.clientWidth - card.getBoundingClientRect().width),
            order: [...grid.querySelectorAll('.pc-card')].map(card => card.className.match(/pc-card-(\\w+)/)[1]),
            stretch: body.parentElement.clientHeight - body.previousElementSibling.offsetHeight - body.offsetHeight}}"""
    page.goto(url + '/pokedex#001')
    expect(page.locator('#detail-body .copy-open').first).to_be_visible()
    # With copies and a family, a family alone, and nothing but stats and places.
    for name in ['Bulbasaur', 'Ivysaur', 'Tauros']:
        if name != 'Bulbasaur':
            page.keyboard.press('Escape')
            page.locator('.dex-card', has_text=name).click()
        expect(page.locator('#detail-name')).to_have_text(name)
        found = page.evaluate(layout)
        assert len(found['ends']) in (0, 2), name
        if found['ends']:
            assert found['tops'][0] == found['tops'][1], name
            assert abs(found['ends'][0] - found['ends'][1]) <= 100, name
        # A card outside the two columns takes the whole row, less the popup's side padding.
        assert max(found['loose']) <= 32, name
        assert abs(found['stretch']) <= 1, name
        assert found['order'][-1] == 'learns', name

    # A phone has one column, in reading order.
    page.keyboard.press('Escape')
    page.locator('.dex-card[data-dex="1"]').click()
    page.set_viewport_size({'width': 390, 'height': 844})
    expect(page.locator('#detail-body .dex-column')).to_have_count(0)
    assert page.evaluate(layout)['order'] == ['copies', 'family', 'base', 'places', 'learns']


def test_the_links_are_one_small_row_at_the_house_key_size(page, game):
    url, _, _, _ = game
    page.goto(url + '/pokedex#001')
    links = page.locator('#detail-body .dex-links .key')
    expect(links).to_have_count(3)
    boxes = links.evaluate_all('keys => keys.map(key => key.getBoundingClientRect().toJSON())')
    assert {box['height'] for box in boxes} == {page.locator('#next-mon').bounding_box()['height']}
    assert len({box['top'] for box in boxes}) == 1
    expect(page.locator('#detail-body .pc-card-links')).to_have_count(0)


@pytest.mark.parametrize('width,columns', [(1280, 2), (390, 1), (320, 1)])
def test_show_all_places_opens_by_keyboard_and_stays_open_through_a_live_refresh(page, game, width, columns):
    url, _, _, _ = game
    sightings = []

    def with_places(route):
        body = route.fetch().json()
        body['entries'][1]['locations'] = [
            {'map': i, 'map_name': f'Mount Mortar {i}F Outside', 'method': 'fish', 'method_label': 'Fishing',
             'rod': rod, 'time': time, 'chance': 30 - i, 'level_range': f'Lv. 10, {time}, {30 - i}%'}
            for i in range(20) for rod, time in (('Old Rod', 'any'), ('Good Rod', 'morning/day'), ('Good Rod', 'night'))]
        route.fulfill(json=body)

    def with_sightings(route):
        body = route.fetch().json()
        body['shiny'] = {**(body.get('shiny') or {}), 'seen_species': list(sightings)}
        route.fulfill(json=body)

    page.set_viewport_size({'width': width, 'height': 900})
    page.clock.install()
    page.route(re.compile(r'/api/pokedex(\?|$)'), with_places)
    page.route(re.compile(r'/api/pokedex/status(\?|$)'), with_sightings)
    page.goto(url + '/pokedex#002')
    places = page.locator('#detail-body .pc-card-places li:visible')
    key = page.locator('#show-places')
    expect(places).to_have_count(8)
    expect(key).to_have_text('Show all 20 places')
    expect(key).to_have_attribute('aria-expanded', 'false')
    # Names line up in each column, and so do the stamps under them.
    for selector in ('strong', '.tag'):
        lefts = page.locator(f'#detail-body .pc-card-places li:visible {selector}').evaluate_all(
            'nodes => nodes.map(node => Math.round(node.getBoundingClientRect().left))')
        assert len(set(lefts)) == columns, selector
    assert page.locator('#detail').evaluate('node => node.scrollWidth - node.clientWidth') == 0

    key.focus()
    before = key.bounding_box()['y']
    page.keyboard.press('Enter')
    expect(places).to_have_count(20)
    expect(key).to_have_text('Show fewer places')
    expect(key).to_have_attribute('aria-expanded', 'true')
    expect(key).to_be_focused()
    assert key.bounding_box()['y'] == before

    sightings.append(2)
    page.clock.fast_forward('00:13')
    expect(page.locator('#detail-body .shiny-seen-badge')).to_be_visible()
    expect(places).to_have_count(20)
    expect(key).to_be_focused()
    page.keyboard.press('Space')
    expect(places).to_have_count(8)
    expect(key).to_be_focused()

    # Another species, or the popup opened again, starts with the short list.
    page.keyboard.press('Enter')
    expect(places).to_have_count(20)
    page.keyboard.press('ArrowRight')
    expect(page.locator('#detail-name')).to_have_text('Venusaur')
    page.keyboard.press('ArrowLeft')
    expect(places).to_have_count(8)


def test_pokedex_detail_lists_how_the_sim_gets_a_species(page, game):
    url, _, _, _ = game
    sources = [{'kind': 'npc_trade', 'label': 'Kyle’s trade', 'detail': 'Violet City, for a Bellsprout',
                'planned': False, 'external': False, 'config': '', 'needs': [69]},
               {'kind': 'walking_reset', 'label': 'Walking reset', 'detail': 'Retry the static encounter',
                'planned': True, 'external': False, 'config': '', 'needs': []}]

    def with_plan(route):
        body = route.fetch().json()
        body['plan'] = [{'dex': 2, 'species': 2, 'status': 'planned', 'reason': 'Walking reset: soon.',
                         'state': 'missing', 'sources': sources}]
        route.fulfill(json=body)

    page.route(re.compile(r'/api/pokedex/status(\?|$)'), with_plan)
    page.goto(url + '/pokedex')
    expect(page.locator('.dex-card')).to_have_count(151)
    page.locator('#status-filter').select_option('planned')
    expect(page.locator('.dex-card')).to_have_count(1)
    page.locator('.dex-card[data-dex="2"]').click()
    section = page.locator('.pc-card-sources')
    expect(section.locator('li')).to_have_count(2)
    expect(section).to_contain_text('Kyle’s trade')
    expect(section.locator('li').nth(1).locator('.tag--signal')).to_have_text('Planned')
    expect(page.locator('.plan-note')).to_contain_text('Planned for this run')


def test_keyboard_focus_stays_on_the_same_pokemon_through_live_repaints(page, game):
    url, _, _, _ = game
    sightings = []

    def with_sightings(route):
        body = route.fetch().json()
        body['shiny'] = {**(body.get('shiny') or {}), 'seen_species': list(sightings)}
        route.fulfill(json=body)

    page.clock.install()
    page.route(re.compile(r'/api/pokedex/status(\?|$)'), with_sightings)
    page.goto(url + '/pokedex')
    expect(page.locator('.dex-card')).to_have_count(151)
    # Past the first batch of cards, so the card comes back in a later frame.
    card = page.locator('#grid .dex-card[data-dex="120"]')
    card.focus()
    sightings.append(7)
    page.clock.fast_forward('00:13')
    expect(page.locator('.dex-card[data-dex="7"] .shiny-seen-badge')).to_be_visible()
    expect(card).to_be_focused()
    # The detail sheet's close returns to the redrawn card, not the one it replaced.
    page.keyboard.press('Enter')
    expect(page.locator('#detail')).to_be_visible()
    sightings.append(8)
    page.clock.fast_forward('00:13')
    expect(page.locator('.dex-card[data-dex="8"] .shiny-seen-badge')).to_have_count(1)
    page.keyboard.press('Escape')
    expect(page.locator('#detail')).to_be_hidden()
    expect(card).to_be_focused()
