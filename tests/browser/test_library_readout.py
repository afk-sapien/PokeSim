"""The readings on a Library card: one strip of the same height in every state, level across a row."""
import re

import pytest

from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from conftest import serve, serve_screens

MIB = 1048576
# The longest name an adventure can have, 120 characters.
LONG = 'The Long Way Round Kanto With Every Badge Every Gift And A Full Box Of Friends To Bring Home Before The Next Trip Begins'
# Name, state, hours played, whether they are a lower bound, and the worker's reading.
CARDS = [
    ('Running', 'running', 9412, False, {'cpu_percent': 47.1, 'memory_bytes': 251 * MIB, 'observed_speed': 4.0}),
    (LONG, 'running', 100000, True,
     {'cpu_percent': 143.2, 'memory_bytes': 999 * MIB, 'observed_speed': 1234.4}),
    ('Full', 'running', 123456, False, {'cpu_percent': 143.2, 'memory_bytes': 1024 * MIB, 'observed_speed': 293.4}),
    ('Measuring', 'running', 12, False, {'cpu_percent': None, 'memory_bytes': None, 'observed_speed': None}),
    ('Stopped', 'stopped', 99999, False, None),
    ('Unread', 'running', None, False, {'cpu_percent': 0.4, 'memory_bytes': 160 * MIB, 'observed_speed': 0.4}),
]


def expect(locator):
    from playwright.sync_api import expect as assertion
    return assertion(locator)


def library(tmp_path, monkeypatch, cards, archived=False):
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        readings = {}
        monkeypatch.setattr(manager.supervisor, 'resources', readings.get)
        for name, state, hours, at_least, reading in cards:
            row = manager.registry.create(name, 'fixture', {}, identifier())
            summary = {'collection': {'played_hours': hours, 'played_at_least': at_least}} if hours is not None else {}
            manager.registry.transition(row['id'], state, 'test setup', summary=summary)
            if archived:
                manager.registry.update(row['id'], archived=True)
            readings[row['id']] = reading
        return create_app(manager)
    return factory


def strip(page, name):
    return page.locator('.adventure-card', has=page.get_by_role('link', name=name, exact=True)).locator('.card-strip')


def lit(reading, key):
    return reading.locator(f'[data-meter="{key}"] i.on')


# 413 and 414 are the two card widths where the strip changes. A card width sets the grid's own.
@pytest.mark.parametrize('width, card_width', [(320, None), (390, None), (768, None), (1600, 413), (1600, 414),
                                               (1280, None), (1440, None), (1600, None)])
def test_card_readings_keep_one_height_and_line_up_across_a_row(page, tmp_path, monkeypatch, width, card_width):
    serve_screens(page)
    with serve(library(tmp_path, monkeypatch, CARDS)) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url)
        if card_width:
            page.add_style_tag(content=f'.adventure-grid {{ grid-template-columns: repeat(3, {card_width}px) }}')
        expect(page.locator('.card-strip')).to_have_count(len(CARDS))
        running, large, full, measuring = (strip(page, CARDS[index][0]) for index in range(4))
        stopped, unread = strip(page, 'Stopped'), strip(page, 'Unread')

        expect(running.locator('dt')).to_have_text(['Hours played', 'Speed', 'CPU', 'Memory'])
        expect(running.locator('dt [title="Hours played"]')).to_have_count(1)
        unseen = running.locator('dt .vh')
        expect(unseen).to_have_text(' played')
        assert unseen.bounding_box()['width'] <= 1 and unseen.bounding_box()['height'] <= 1
        expect(running.locator('dd.readout')).to_have_text(['9,412', '4.0×', '47.1%', '251 MiB'])
        expect(large.locator('dt')).to_have_text(['Hours played, at least', 'Speed', 'CPU', 'Memory'])
        expect(large.locator('dt [title="At least 100,000 hours played"]')).to_have_count(1)
        # From 100,000 hours on, thousands to look at and the whole number for a screen reader.
        expect(large.locator('dd.readout')).to_have_text(['100.0K100,000', '1,234×', '143.2%', '999 MiB'])
        expect(large.locator('dd [aria-hidden="true"]')).to_have_text('100.0K')
        expect(large.locator('.card-played dd .unit')).to_have_text('K')
        expect(full.locator('dt [title="123,456 hours played"]')).to_have_count(1)
        expect(full.locator('dd.readout')).to_have_text(['123.4K123,456', '293×', '143.2%', '1.0 GiB'])
        expect(measuring.locator('dd.readout')).to_have_text(['12', '—', '—', '—'])
        expect(stopped.locator('dd.readout')).to_have_text(['99,999', '—', '—', '—'])
        expect(unread.locator('dd.readout')).to_have_text(['—', '0.4×', '0.4%', '160 MiB'])

        # Ten cells each. CPU is full at one core and memory at 1 GiB, and any use at all lights one cell.
        cells = {'Running': (5, 2), 'Measuring': (0, 0), 'Stopped': (0, 0), 'Unread': (1, 2)}
        for name, (cpu, memory) in cells.items():
            reading = strip(page, name)
            expect(reading.locator('.meter[aria-hidden="true"][data-level="signal"] i')).to_have_count(20)
            expect(lit(reading, 'cpu')).to_have_count(cpu)
            expect(lit(reading, 'memory')).to_have_count(memory)
        expect(lit(large, 'cpu')).to_have_count(10)
        expect(lit(large, 'memory')).to_have_count(10)

        cards = page.locator('.adventure-card').evaluate_all('''cards => cards.map(card => {
            const strip = card.querySelector('.card-strip').getBoundingClientRect()
            const keys = card.querySelector('.card-actions').getBoundingClientRect()
            return {row: Math.round(card.getBoundingClientRect().top), top: strip.top, bottom: strip.bottom, keys: keys.top}
        })''')
        assert max(card['bottom'] - card['top'] for card in cards) - min(card['bottom'] - card['top'] for card in cards) < 1
        rows = {}
        for card in cards:
            rows.setdefault(card['row'], []).append(card)
        for row in rows.values():
            for edge in ('top', 'keys'):
                assert max(card[edge] for card in row) - min(card[edge] for card in row) < 1, edge

        for card in page.locator('.adventure-card').all():
            sizes = card.evaluate('''card => {
                const size = element => parseFloat(getComputedStyle(element).fontSize)
                const texts = [...card.querySelectorAll('*')].filter(element =>
                    [...element.childNodes].some(node => node.nodeType === 3 && node.textContent.trim()))
                return {name: size(card.querySelector('.card-name')),
                        others: texts.filter(element => !element.matches('.card-name')).map(size),
                        labels: [...card.querySelectorAll('.card-strip dt')].map(size),
                        values: [...card.querySelectorAll('.card-strip dd.readout')].map(size)}
            }''')
            assert sizes['name'] > max(sizes['others']) and max(sizes['labels']) == min(sizes['others']), sizes
            assert sizes['name'] == 24 and set(sizes['values']) == {16}, sizes

        # A card narrower than 414px has hours and speed over CPU and memory.
        across = page.locator('.adventure-card').first.bounding_box()['width'] >= 414
        assert across == (width >= 1440 and card_width != 413)
        cells = page.locator('.card-strip').evaluate_all("""strips => strips.map(strip => {
            const place = element => element.getBoundingClientRect()
            const {left, top} = place(strip)
            const lines = part => [...strip.children].map(cell => Math.round(place(cell.querySelector(part)).bottom - top))
            return {labels: lines('dt'), values: lines('dd.readout'),
                    edges: [...strip.children].map(cell => Math.round(place(cell).left - left))}
        })""")
        assert all(cell == cells[0] for cell in cells), cells
        for hours, speed, cpu, memory in (cells[0]['labels'], cells[0]['values']):
            assert hours == speed and cpu == memory and (hours == cpu if across else hours < cpu), cells
        assert len(set(cells[0]['edges'])) == (4 if across else 2), cells

        for card in page.locator('.adventure-card').all():
            shape = card.evaluate("""card => {
                const span = element => {
                    const {left, width} = element.getBoundingClientRect()
                    return [left, width]
                }
                return {cells: [...card.querySelectorAll('.card-strip > div')].map(span),
                        keys: [...card.querySelectorAll('.card-open > *')].map(span),
                        meters: [...card.querySelectorAll('.card-strip .meter')].map(span)}
            }""")
            widths = [width for _, width in shape['cells']]
            assert len(widths) == 4 and widths == pytest.approx([widths[0]] * 4, abs=0.1), shape
            assert [width for _, width in shape['meters']] == pytest.approx([widths[0]] * 2, abs=0.1), shape
            if across:
                for cell, key in zip(shape['cells'], shape['keys'], strict=True):
                    assert cell == pytest.approx(key, abs=0.1), shape

        rules = page.locator('.card-strip').first.evaluate("""strip => {
            const place = element => element.getBoundingClientRect()
            const [hours, speed, cpu] = strip.children
            const line = getComputedStyle(strip, '::before')
            return {over: [place(hours).top - place(strip).top, place(cpu).top - place(hours).bottom],
                    line: [line.content, parseFloat(line.width)], width: place(strip).width}
        }""")
        assert rules['over'][0] == pytest.approx(13, abs=0.1)
        assert rules['line'][0] == ('none' if across else '""')
        if not across:
            # One unbroken line under hours and speed, with the same space over and under it.
            assert rules['over'][1] == pytest.approx(25, abs=0.1)
            assert rules['line'][1] == pytest.approx(rules['width'], abs=0.1)

        spill = page.locator('.card-strip dt, .card-strip dd.readout').evaluate_all('''values => values.map(value => {
            const text = document.createRange()
            text.selectNodeContents(value)
            const unseen = value.querySelector('.vh')
            if (unseen) text.setEndBefore(unseen)
            const {right} = text.getBoundingClientRect()
            return {text: value.textContent, over: right - value.getBoundingClientRect().right}
        }).filter(({over}) => over > 0)''')
        assert spill == []
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


# Zoomed out, a hairline is a whole device pixel and so wider than 1px, which leaves less room inside the card.
@pytest.mark.parametrize('zoom', [1, 0.9, 0.75, 0.5])
def test_the_widest_row_of_cards_stays_four_across_when_zoomed_out(browser, tmp_path, monkeypatch, zoom):
    # Only a browser started at the scale rounds borders as its own zoom does.
    zoomed = browser.browser_type.launch(args=[f'--force-device-scale-factor={zoom}'])
    try:
        page = zoomed.new_context(no_viewport=True).new_page()
        serve_screens(page)
        with serve(library(tmp_path, monkeypatch, CARDS[:1])) as url:
            page.goto(url)
            page.add_style_tag(content='.adventure-grid { grid-template-columns: 416px }')
            assert page.evaluate('devicePixelRatio') == pytest.approx(zoom)
            tops = strip(page, 'Running').evaluate(
                'strip => [...strip.children].map(cell => cell.getBoundingClientRect().top)')
            assert max(tops) - min(tops) < 1, tops
            page.close()
    finally:
        zoomed.close()


@pytest.mark.parametrize('width', [320, 1280])
def test_the_hours_label_shows_its_tooltip_under_the_pointer(page, tmp_path, monkeypatch, width):
    serve_screens(page)
    with serve(library(tmp_path, monkeypatch, CARDS[:1])) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url)
        label = strip(page, 'Running').locator('dt').first
        label.scroll_into_view_if_needed()
        assert label.evaluate("""label => {
            const text = document.createRange()
            text.selectNode(label.querySelector('[title]').firstChild)
            const {left, top, width, height} = text.getBoundingClientRect()
            return document.elementFromPoint(left + width / 2, top + height / 2).closest('[title]')?.title
        }""") == 'Hours played'


@pytest.mark.parametrize('spot', ['.card-played .readout', '[data-usage="speed"]', '[data-usage="cpu"]', '[data-meter="cpu"]',
                                  '[data-usage="memory"]', '[data-meter="memory"]'])
def test_a_click_on_a_reading_opens_the_adventure(page, tmp_path, monkeypatch, spot):
    serve_screens(page)
    opened = re.compile(r'/games/[0-9a-f]{32}/$')
    page.route(opened, lambda route: route.fulfill(body='<title>Opened</title>', content_type='text/html'))
    with serve(library(tmp_path, monkeypatch, CARDS[:1])) as url:
        page.goto(url)
        reading = strip(page, 'Running').locator(spot)
        reading.scroll_into_view_if_needed()
        box = reading.bounding_box()
        page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
        expect(page).to_have_url(opened)


@pytest.mark.parametrize('width', [320, 1280])
@pytest.mark.parametrize('archived', [False, True])
def test_a_long_name_stays_on_one_line_and_can_be_read_whole(page, tmp_path, monkeypatch, width, archived):
    assert len(LONG) == 120
    serve_screens(page)
    state = 'stopped' if archived else 'running'
    cards = [('Red', state, 12, False, None), (LONG, state, 12, False, None)]
    with serve(library(tmp_path, monkeypatch, cards, archived)) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url + ('/?view=archived' if archived else ''))
        short, long = (page.get_by_role('link', name=name, exact=True).locator('.card-name') for name in ('Red', LONG))
        expect(long).to_have_text(LONG)
        for name, text in ((short, 'Red'), (long, LONG)):
            expect(name).to_have_attribute('title', text)
            assert name.evaluate('name => getComputedStyle(name).textOverflow') == 'ellipsis'
        assert long.bounding_box()['height'] == short.bounding_box()['height']
        assert long.evaluate('name => name.scrollWidth > name.clientWidth')
        assert short.evaluate('name => name.scrollWidth <= name.clientWidth')
        for spot, title in (('.card-name', LONG), ('.card-screen', None)):
            card = page.locator('.adventure-card', has=long)
            part = card.locator(spot)
            part.scroll_into_view_if_needed()
            box = part.bounding_box()
            hit = page.evaluate("""([x, y]) => {
                const top = document.elementFromPoint(x, y)
                return [top.closest('a')?.className, top.closest('[title]')?.title ?? null]
            }""", [box['x'] + box['width'] / 2, box['y'] + box['height'] / 2])
            assert hit == ['card-link', title], spot


@pytest.mark.parametrize('name, hover', [('Red', False), ('Red', True), ('Pokémon Blue', False), ('ÉÇÅ Ž Ģ', False),
                                         ('🎮 Red g', False)])
def test_a_short_name_and_its_hover_underline_are_not_cut(page, tmp_path, monkeypatch, name, hover):
    serve_screens(page)
    with serve(library(tmp_path, monkeypatch, [(name, 'stopped', 12, False, None)])) as url:
        page.set_viewport_size({'width': 1280, 'height': 1000})
        page.goto(url)
        page.evaluate('document.fonts.ready')
        body = page.locator('.card-body')
        body.scroll_into_view_if_needed()
        box = body.bounding_box()
        # From 2px into the text, past the smoothed edge of the first letter.
        area = {'x': box['x'] + 18, 'y': box['y'], 'width': box['width'] - 18, 'height': box['height']}
        plain = page.screenshot(clip=area, animations='disabled')
        if hover:
            body.hover()
        shown = page.screenshot(clip=area, animations='disabled')
        page.add_style_tag(content='.card-name { overflow: visible !important }')
        assert page.screenshot(clip=area, animations='disabled') == shown
        assert (shown != plain) == hover


@pytest.mark.parametrize('archived', [False, True])
def test_a_card_with_a_note_keeps_its_strip_level_with_its_row(page, tmp_path, monkeypatch, archived):
    serve_screens(page)
    cards = [('Red', 'stopped', 12, False, None), ('Noted', 'stopped', 12, False, None), ('Blue', 'stopped', 12, False, None)]
    build = library(tmp_path, monkeypatch, cards, archived)

    def noted(url):
        app = build(url)
        registry = app.state.manager.registry
        row = next(row for row in registry.adventures() if row['name'] == 'Noted')
        registry.update(row['id'], provenance={'trading_blocked': True, 'reason': 'Restored backup copies do not automatically trade'})
        return app
    with serve(noted) as url:
        page.set_viewport_size({'width': 1280, 'height': 1000})
        page.goto(url + ('/?view=archived' if archived else ''))
        page.add_style_tag(content='.adventure-grid { grid-template-columns: repeat(3, 340px) }')
        expect(page.locator('.card-body .card-error')).to_have_count(1)
        strips = [strip(page, name).bounding_box() for name, *_ in cards]
        assert len({box['y'] for box in strips}) == 1 and len({box['height'] for box in strips}) == 1, strips


def test_refreshed_readings_are_not_announced(page, tmp_path, monkeypatch):
    serve_screens(page)
    with serve(library(tmp_path, monkeypatch, CARDS[:1])) as url:
        page.goto(url)
        # The card list announces its changes. A reading that moves every few seconds must not.
        assert strip(page, 'Running').locator('[data-usage="cpu"]').evaluate(
            'reading => reading.closest("[aria-live]").getAttribute("aria-live")') == 'off'


def test_lit_and_unlit_cells_differ_in_forced_colors(page, tmp_path, monkeypatch):
    serve_screens(page)
    page.emulate_media(forced_colors='active')
    with serve(library(tmp_path, monkeypatch, CARDS[:1])) as url:
        page.goto(url)
        reading = strip(page, 'Running')
        expect(lit(reading, 'cpu')).to_have_count(5)
        for level in ('signal', 'ok', 'warn', 'crit', None):
            on, off, highlight, canvas = reading.locator('[data-meter="cpu"]').evaluate('''(meter, level) => {
                if (level) meter.dataset.level = level
                else delete meter.dataset.level
                const system = color => {
                    const probe = document.body.appendChild(document.createElement('i'))
                    probe.style.background = color
                    const shown = getComputedStyle(probe).backgroundColor
                    probe.remove()
                    return shown
                }
                const shown = cell => getComputedStyle(meter.querySelector(cell)).backgroundColor
                return [shown('i.on'), shown('i:not(.on)'), system('Highlight'), system('Canvas')]
            }''', level)
            assert (on, off) == (highlight, canvas), level
            assert on != off, level


def test_an_unchanged_reading_is_left_alone_and_a_new_one_is_drawn(page, tmp_path, monkeypatch):
    serve_screens(page)
    usage = {'cpu_percent': 47.1, 'memory_bytes': 251 * MIB}
    with serve(library(tmp_path, monkeypatch, [('Running', 'running', 12, False, usage)])) as url:
        page.goto(url)
        reading = strip(page, 'Running')
        expect(lit(reading, 'memory')).to_have_count(2)
        # A refresh that works on an unchanged card would undo these marks.
        reading.evaluate('''strip => {
            strip.querySelector('[data-usage="memory"]').textContent = 'marked'
            strip.querySelector('[data-meter="memory"] i').classList.remove('on')
        }''')
        # The second answer means the page has finished with the first.
        for _ in range(2):
            with page.expect_response('**/api/v1/adventures'):
                pass
        expect(reading.locator('[data-usage="memory"]')).to_have_text('marked')
        expect(lit(reading, 'memory')).to_have_count(1)
        usage['memory_bytes'] = 410 * MIB
        expect(reading.locator('[data-usage="memory"]')).to_have_text('410 MiB', timeout=10000)
        expect(lit(reading, 'memory')).to_have_count(4)


def test_an_archived_card_shows_its_hours_alone(page, tmp_path, monkeypatch):
    with serve(library(tmp_path, monkeypatch, [CARDS[4], ('Unread', 'stopped', None, False, None)], archived=True)) as url:
        page.goto(url + '/?view=archived')
        expect(page.locator('.adventure-card')).to_have_count(2)
        expect(strip(page, 'Stopped').locator('dt')).to_have_text(['Hours played'])
        expect(strip(page, 'Stopped').locator('dt .vh')).to_have_text(' played')
        expect(strip(page, 'Stopped').locator('dd.readout')).to_have_text(['99,999'])
        expect(strip(page, 'Unread')).to_have_count(0)
        page.set_viewport_size({'width': 320, 'height': 1000})
        assert strip(page, 'Stopped').evaluate('strip => getComputedStyle(strip, "::before").content') == 'none'
