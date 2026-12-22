"""The readings on a Library card: one strip of the same height in every state, level across a row."""
import re
from pathlib import Path

import pytest

from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from conftest import serve, serve_screens

MIB = 1048576
# Name, state, hours played, whether they are a lower bound, and the worker's reading.
CARDS = [
    ('Running', 'running', 9412, False, {'cpu_percent': 47.1, 'memory_bytes': 251 * MIB}),
    ('A Long Name On Two Lines', 'running', 46003, True,
     {'cpu_percent': 143.2, 'memory_bytes': 1024 * MIB}),
    ('Measuring', 'running', 12, False, {'cpu_percent': None, 'memory_bytes': None}),
    ('Stopped', 'stopped', 46003, False, None),
    ('Unread', 'running', None, False, {'cpu_percent': 0.4, 'memory_bytes': 160 * MIB}),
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


# A phone, the narrowest desktop card and two desktop pages. A card width sets the grid's own.
@pytest.mark.parametrize('width, card_width', [(320, None), (390, None), (1280, 340), (1280, None), (1600, None)])
def test_card_readings_keep_one_height_and_line_up_across_a_row(page, tmp_path, monkeypatch, width, card_width):
    serve_screens(page)
    with serve(library(tmp_path, monkeypatch, CARDS)) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url)
        if card_width:
            page.add_style_tag(content=f'.adventure-grid {{ grid-template-columns: repeat(3, {card_width}px) }}')
        expect(page.locator('.card-strip')).to_have_count(len(CARDS))
        running, large, measuring = (strip(page, CARDS[index][0]) for index in range(3))
        stopped, unread = strip(page, 'Stopped'), strip(page, 'Unread')

        expect(running.locator('dt')).to_have_text(['Hours played', 'CPU', 'Memory'])
        expect(running.locator('dd.readout')).to_have_text(['9,412', '47.1%', '251 MiB'])
        expect(large.locator('dd.readout')).to_have_text(['46,003+', '143.2%', '1,024 MiB'])
        expect(measuring.locator('dd.readout')).to_have_text(['12', '—', '—'])
        expect(stopped.locator('dd.readout')).to_have_text(['46,003', '—', '—'])
        expect(unread.locator('dd.readout')).to_have_text(['—', '0.4%', '160 MiB'])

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

        # Every label and number is whole inside its own cell, clear of the rule beside it.
        spill = page.locator('.card-strip dt, .card-strip dd.readout').evaluate_all('''values => values.map(value => {
            const text = document.createRange()
            text.selectNodeContents(value)
            return {text: value.textContent, over: text.getBoundingClientRect().right - value.getBoundingClientRect().right}
        }).filter(({over}) => over > 0.5)''')
        assert spill == []
        assert page.locator('.card-strip').evaluate_all('strips => strips.every(strip => strip.scrollWidth <= strip.clientWidth)')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')

        folder = Path('/tmp/pokesim-library-ui')
        folder.mkdir(exist_ok=True)
        for theme in ('Light', 'Dark'):
            page.get_by_role('button', name=theme, exact=True).click()
            page.evaluate('window.scrollTo(0, 0)')
            page.screenshot(path=str(folder / f'readout-{theme.lower()}-{width}-{card_width or "auto"}.png'),
                            full_page=True, animations='disabled')


@pytest.mark.parametrize('spot', ['.card-played .readout', '[data-usage="cpu"]', '[data-meter="cpu"]',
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


def test_an_archived_card_shows_its_hours_alone(page, tmp_path, monkeypatch):
    with serve(library(tmp_path, monkeypatch, [CARDS[3], ('Unread', 'stopped', None, False, None)], archived=True)) as url:
        page.goto(url + '/?view=archived')
        expect(page.locator('.adventure-card')).to_have_count(2)
        expect(strip(page, 'Stopped').locator('dt')).to_have_text(['Hours played'])
        expect(strip(page, 'Stopped').locator('dd.readout')).to_have_text(['46,003'])
        expect(strip(page, 'Unread')).to_have_count(0)
