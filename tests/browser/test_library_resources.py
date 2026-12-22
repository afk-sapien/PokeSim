"""Resource cards, save downloads, and logo navigation on real rendered pages."""
import io
from pathlib import Path

import pytest
from PIL import Image

from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from pokesim.web.pages import render_game_page
from conftest import refused, serve, serve_screens


def expect(locator):
    from playwright.sync_api import expect as assertion
    return assertion(locator)


@pytest.mark.parametrize('width', [320, 390, 640, 800, 1000, 1100, 1280, 1600])
def test_library_usage_updates_without_replacing_cards(page, tmp_path, monkeypatch, width):
    usage = {'cpu_percent': 83.4, 'memory_bytes': 244 * 1048576, 'observed_speed': 2.3, 'speed_status': 'ready'}
    managers = []
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        managers.append(manager)
        monkeypatch.setattr(manager, 'start', lambda: None)
        monkeypatch.setattr(manager.supervisor, 'resources', lambda aid: usage)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        row = manager.registry.create('Blue', 'fixture', {}, identifier())
        manager.registry.transition(row['id'], 'running', 'test setup', summary={
            'collection': {'registered': 140, 'dex_total': 151, 'level100_species': 6, 'shinies_held': 1,
                           'league_wins': 52, 'as_of': 1790697600, 'played_hours': 9412, 'played_at_least': False}})
        return create_app(manager)
    image = io.BytesIO()
    Image.new('RGB', (160, 144), '#99aa77').save(image, 'JPEG')
    page.route('**/frame.jpg*', lambda route: route.fulfill(body=image.getvalue(), content_type='image/jpeg'))
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url)
        card = page.locator('.adventure-card')
        # The hours played are the largest reading. CPU and memory stand beside them, always in view.
        played = page.locator('.card-played .readout')
        expect(played).to_have_text('9,412')
        readings = card.locator('.card-usage .readout')
        expect(readings).to_have_text(['83.4%', '244 MiB'])
        size = '(value) => parseFloat(getComputedStyle(value).fontSize)'
        assert played.evaluate(size) > readings.first.evaluate(size)
        expect(page.locator('.card-technical, [data-usage="speed"], .card-stats, .card-more, .card-log')).to_have_count(0)
        expect(page.get_by_role('menuitem')).to_have_count(0)
        expect(card.get_by_role('link')).to_have_count(1)
        expect(page.get_by_role('link', name='Open adventure')).to_have_count(0)
        expect(card.locator('[data-action="delete"]')).to_have_count(0)
        page.evaluate('window.originalCard = document.querySelector(".adventure-card")')
        # The name is the one link, and it covers the card: a click anywhere off the buttons opens the adventure.
        name = card.get_by_role('link', name='Blue', exact=True)
        expect(name).to_have_attribute('href', f"/games/{managers[0].registry.adventures()[0]['id']}/")
        for spot in ('.card-played', '.card-screen', '.card-banner'):
            box = card.locator(spot).bounding_box()
            assert card.evaluate('(card, [x, y]) => document.elementFromPoint(x, y)?.closest("a")?.className',
                                 [box['x'] + box['width'] / 2, box['y'] + box['height'] / 2]) == 'card-link', spot
        # The CPU and memory labels each say their meter's scale in a tooltip, so they sit above the link and a hover reaches them.
        for label, scale in zip(card.locator('.card-usage dt span').all(), ('one full processor core', '1 GiB'), strict=True):
            assert scale in label.get_attribute('title')
            label.scroll_into_view_if_needed()
            box = label.bounding_box()
            assert box['width'] < 80
            assert label.evaluate('(label, [x, y]) => document.elementFromPoint(x, y) === label',
                                  [box['x'] + box['width'] / 2, box['y'] + box['height'] / 2])
        # Each action is an icon button with a name and a tooltip, on one row, above the link.
        labels = ['Stop Blue', 'Download save for Blue', 'Archive Blue', 'Settings for Blue']
        buttons = [card.get_by_role('button', name=label, exact=True) for label in labels]
        boxes = []
        for button in buttons:
            expect(button).to_be_enabled()
            assert button.get_attribute('title')
            expect(button.locator('svg')).to_have_count(1)
            # elementFromPoint sees only the viewport, and the row can sit below it on a narrow page.
            button.scroll_into_view_if_needed()
            box = button.bounding_box()
            assert box['height'] >= 44 and box['width'] >= 44
            assert button.evaluate('(button, [x, y]) => document.elementFromPoint(x, y)?.closest("button") === button',
                                   [box['x'] + box['width'] / 2, box['y'] + box['height'] / 2])
            boxes.append(box)
        assert len({round(box['y']) for box in boxes}) == 1
        assert all(left['x'] + left['width'] <= right['x'] for left, right in zip(boxes, boxes[1:]))
        # Four equal columns fill the row from edge to edge.
        assert max(box['width'] for box in boxes) - min(box['width'] for box in boxes) < 1
        row = card.locator('.card-open').bounding_box()
        assert abs(boxes[0]['x'] - row['x']) < 1
        assert abs(boxes[-1]['x'] + boxes[-1]['width'] - row['x'] - row['width']) < 1
        # By keyboard: the name, then each action in order.
        name.focus()
        for button in buttons:
            page.keyboard.press('Tab')
            expect(button).to_be_focused()
        if card.evaluate('(card) => card.clientWidth') >= 320:
            assert page.locator('.card-screen img').bounding_box()['width'] == 320
        expect(card.locator('[data-meter="cpu"] i.on')).to_have_count(8)
        expect(card.locator('[data-meter="memory"] i.on')).to_have_count(2)
        usage.update(cpu_percent=47.1, memory_bytes=410 * 1048576, observed_speed=18.7)
        expect(readings).to_have_text(['47.1%', '410 MiB'], timeout=10000)
        expect(card.locator('[data-meter="cpu"] i.on')).to_have_count(5)
        expect(card.locator('[data-meter="memory"] i.on')).to_have_count(4)
        assert page.evaluate('window.originalCard === document.querySelector(".adventure-card")')
        # A new reading redraws the card, and the focused button keeps focus on the new copy.
        buttons[1].focus()
        stored = managers[0].registry.adventures()[0]
        managers[0].registry.update(stored['id'], summary={
            **stored['summary'], 'collection': {**stored['summary']['collection'], 'played_hours': 9413}})
        expect(played).to_have_text('9,413', timeout=10000)
        assert not page.evaluate('window.originalCard === document.querySelector(".adventure-card")')
        expect(buttons[1]).to_be_focused()
        # The new copy gets the unchanged reading too.
        expect(readings).to_have_text(['47.1%', '410 MiB'])
        expect(card.locator('[data-meter="memory"] i.on')).to_have_count(4)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert page.locator('.card-screen').bounding_box()['width'] <= page.locator('.adventure-card').bounding_box()['width']
        folder = Path('/tmp/pokesim-library-ui')
        folder.mkdir(exist_ok=True)
        page.evaluate('window.scrollTo(0, 0)')
        page.screenshot(path=str(folder / f'library-{width}.png'), full_page=True, animations='disabled')
        page.get_by_role('button', name='Dark', exact=True).click()
        page.evaluate('window.scrollTo(0, 0)')
        page.screenshot(path=str(folder / f'library-dark-{width}.png'), full_page=True, animations='disabled')
        page.get_by_role('button', name='Settings for Blue', exact=True).click()
        dialog = page.get_by_role('dialog', name='Adventure settings')
        expect(dialog).to_be_visible()
        expect(dialog.get_by_label('Custom Mew event', exact=True)).to_be_disabled()
        page.screenshot(path=str(folder / f'settings-{width}.png'), animations='disabled')
        overflow = dialog.evaluate('node => [...node.querySelectorAll("*")].filter(el => el.getBoundingClientRect().right > node.getBoundingClientRect().right).map(el => ({tag: el.tagName, id: el.id, cls: el.className, text: el.textContent.slice(0, 40)}))')
        assert dialog.evaluate('(node) => node.scrollWidth <= node.clientWidth'), overflow


def test_a_failed_cards_reason_can_be_selected_and_copied(page, tmp_path, monkeypatch):
    """The card's one link is stretched over the card, and the reason has to sit above it."""
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        row = manager.registry.create('Blue', 'fixture', {}, identifier())
        manager.registry.transition(row['id'], 'failed', 'test setup', error='The worker ended early')
        return create_app(manager)
    with serve(factory) as url:
        page.goto(url)
        reason = page.locator('.adventure-card .card-error')
        expect(reason).to_be_visible()
        text = reason.inner_text()
        reason.click(click_count=3)
        assert page.evaluate('getSelection().toString().trim()') == text.strip()
        assert page.url.rstrip('/') == url.rstrip('/')


@pytest.mark.parametrize('width', [320, 390, 1280])
def test_logo_returns_to_library_without_a_separate_button(page, game, width):
    url, _, _, _ = game
    # Use the real managed page renderer with the synthetic worker API behind it.
    html = render_game_page('index.html', base_path='/games/example', adventure_id='example', adventure_name='Blue')
    page.route('**/games/example/**', lambda route: route.continue_(
        url=route.request.url.replace('/games/example/', '/')))
    page.route('**/managed-preview', lambda route: route.fulfill(body=html, content_type='text/html'))
    # The adventure switcher asks the Library for the list, which this lone game worker does not serve.
    page.route('**/api/v1/adventures', lambda route: route.fulfill(json={'adventures': [
        {'id': 'example', 'name': 'Blue', 'version': 'blue', 'archived': False}]}))
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url + '/managed-preview')
    button = page.get_by_role('link', name='PokeSim library', exact=True)
    expect(page.get_by_role('link', name='Back to Library', exact=True)).to_have_count(0)
    expect(page.locator('#export-save')).to_have_count(0)
    expect(page.get_by_role('combobox', name='Switch adventure')).to_be_visible()
    expect(button).to_be_visible()
    assert button.get_attribute('href') == '/'
    box = button.bounding_box()
    assert box['height'] >= 44 and box['width'] >= 120
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    folder = Path('/tmp/pokesim-library-ui')
    folder.mkdir(exist_ok=True)
    page.screenshot(path=str(folder / f'return-{width}.png'))
    button.click()
    expect(page).to_have_url(url + '/')


@pytest.mark.parametrize('expired', [False, True])
def test_library_downloads_selected_save_and_reports_busy_game(page, tmp_path, monkeypatch, expired, expected_errors):
    # The last download is answered with a busy refusal, and an expired session refuses the first one.
    expected_errors(*refused('/api/export-save', 409))
    if expired:
        expected_errors(*refused('/api/export-save', 403))
    serve_screens(page)
    games = {}
    requests = []
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        for name, state in [('Blue', 'running'), ('Red', 'stopped')]:
            row = manager.registry.create(name, 'fixture', {}, identifier())
            manager.registry.transition(row['id'], state, 'test setup')
            games[name] = row['id']
        return create_app(manager)
    def export(route):
        requests.append(route.request)
        if expired and len(requests) == 1:
            route.fulfill(status=403, json={'code': 'csrf_expired', 'detail': 'Reload this page before making changes'})
        else:
            route.fulfill(body=bytes(32768), content_type='application/octet-stream',
                          headers={'Content-Disposition': 'attachment' + chr(59) + ' filename="Blue.sav"'})
    page.route('**/api/export-save', export)
    with serve(factory) as url:
        page.goto(url)
        blue = page.locator(f'[data-adventure-id="{games["Blue"]}"]')
        red = page.locator(f'[data-adventure-id="{games["Red"]}"]')
        # A stopped card downloads from its last good save, so its key works too.
        expect(red.get_by_role('button', name='Download save for Red')).to_be_enabled()
        expect(red.locator('button:disabled')).to_have_count(0)
        with page.expect_download() as downloaded:
            blue.get_by_role('button', name='Download save for Blue').click()
        result = downloaded.value
        assert result.suggested_filename == 'Blue.sav'
        result.save_as(tmp_path / 'Blue.sav')
        assert (tmp_path / 'Blue.sav').read_bytes() == bytes(32768)
        assert len(requests) == (2 if expired else 1)
        for request in requests:
            assert request.url == f'{url}/games/{games["Blue"]}/api/export-save'
            assert request.method == 'POST'
            assert request.headers['x-pokesim-csrf']
        expect(page).to_have_url(url + '/')
        expect(page.locator('#notice')).to_contain_text('Save downloaded.')
        page.unroute('**/api/export-save')
        page.route('**/api/export-save', lambda route: route.fulfill(
            status=409, json={'detail': 'Wait for the battle to finish.'}))
        blue.get_by_role('button', name='Download save for Blue').click()
        expect(page.locator('#notice')).to_have_text('Wait for the battle to finish.')
        expect(blue.get_by_role('button', name='Download save for Blue')).to_be_enabled()


@pytest.mark.parametrize('width', [320, 1280])
def test_adventure_speed_changes_independently_and_global_controls_are_removed(page, tmp_path, monkeypatch, width):
    games = []
    managers = []
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        managers.append(manager)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        for name, speed in [('Blue', 0.75 if width == 320 else 4), ('Red', 16)]:
            game = manager.registry.create(name, 'fixture', {'speed': speed}, identifier())
            games.append(game)
            manager.registry.transition(game['id'], 'running', 'test setup')
        return create_app(manager)
    serve_screens(page)
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 900})
        page.goto(url)
        cards = page.locator('.adventure-card')
        expect(cards).to_have_count(2)
        cards.first.locator('.card-settings').click()
        dialog = page.get_by_role('dialog', name='Adventure settings')
        speed = dialog.get_by_role('combobox', name='Simulation speed', exact=True)
        expect(speed).to_be_enabled()
        expect(speed).to_have_value('0.75' if width == 320 else '4')
        speed.select_option('0')
        assert dialog.evaluate('node => node.scrollWidth <= node.clientWidth')
        page.screenshot(path=f'/tmp/pokesim-per-speed-{width}.png', full_page=True)
        dialog.get_by_role('button', name='Save adventure settings').click()
        expect(dialog).not_to_be_visible()
        assert managers[0].registry.adventure(games[0]['id'])['settings']['speed'] == 0
        assert managers[0].registry.adventure(games[1]['id'])['settings']['speed'] == 16
        page.reload()
        cards.first.locator('.card-settings').click()
        expect(speed).to_have_value('0')
        page.keyboard.press('Escape')
        page.goto(url + '/settings')
        expect(page.locator('#create-backup')).to_be_visible()
        assert page.locator('#simulation-speed, #max-running, #settings-form').count() == 0
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=f'/tmp/pokesim-global-settings-{width}.png', full_page=True)


def test_running_adventure_archive_saves_and_stops_first_and_delete_waits_in_the_archive(page, tmp_path, monkeypatch):
    captured = {}
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'red')
        row = manager.registry.create('Disposable', 'fixture', {}, identifier())
        manager.registry.transition(row['id'], 'running', 'test setup', desired_state='running')
        path = manager.root / 'adventures' / row['id']
        saved = []
        original = manager.supervisor.stop
        def stop(aid, **kwargs):
            assert path.exists()
            assert not manager.registry.adventure(aid)['archived']
            (path / 'save.state').write_bytes(b'latest progress')
            saved.append(aid)
            return original(aid, **kwargs)
        monkeypatch.setattr(manager.supervisor, 'stop', stop)
        captured.update(manager=manager, row=row, path=path, saved=saved)
        return create_app(manager)
    serve_screens(page)
    with serve(factory) as url:
        page.goto(url)
        page.get_by_role('button', name='Archive Disposable', exact=True).click()
        expect(page.locator('.adventure-card')).to_have_count(0)
        assert captured['saved'] == [captured['row']['id']]
        assert (captured['path'] / 'save.state').read_bytes() == b'latest progress'
        row = captured['manager'].registry.adventure(captured['row']['id'])
        assert row['archived'] and row['state'] == 'stopped'
        # Delete lives in the archive, behind the type-the-name confirmation.
        page.get_by_role('navigation', name='Library view').get_by_role('link', name='Archived', exact=True).click()
        expect(page).to_have_url(url + '/?view=archived')
        archived = page.locator(f'[data-adventure-id="{row["id"]}"]')
        expect(archived.get_by_role('button', name='Restore', exact=True)).to_be_enabled()
        archived.get_by_role('button', name='Delete Disposable', exact=True).click()
        page.locator('#delete-confirmation').fill('Disposable')
        page.get_by_role('button', name='Delete adventure', exact=True).click()
        expect(page.locator('.adventure-card')).to_have_count(0)
        expect(page.locator('#empty-archived')).to_have_text('No archived adventures.')
        assert not captured['path'].exists()


@pytest.mark.parametrize('width', [390, 1280])
def test_library_has_three_tabs_and_the_old_trading_address_lands_on_the_library(page, tmp_path, monkeypatch, width):
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        manager.registry.create('Red Sprout', 'fixture', {}, identifier())
        return create_app(manager)
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        # Trading lives inside each game. The library keeps Library, Notifications and Settings.
        page.goto(url + '/trading')
        expect(page).to_have_url(url + '/')
        nav = page.get_by_role('navigation', name='Application')
        expect(nav.get_by_role('link')).to_have_text(['Library', 'Notifications', 'Settings'])
        expect(page.locator('a[href="/trading"], #trade-queued, #trade-howto')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [320, 390, 1440])
@pytest.mark.parametrize('name', ['Blue', 'The long way round to Cerulean Cave'])
def test_a_card_keeps_its_height_and_its_keys_in_every_state(page, tmp_path, monkeypatch, width, name):
    usage = {'cpu_percent': 1183.4, 'memory_bytes': 1244 * 1048576, 'observed_speed': 2.3, 'speed_status': 'ready'}
    waiting = 'Will stop after the pending trade is resolved'
    error = 'The game data for this cartridge could not be read from the disk it was kept on. ' * 6
    captured = {}
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        monkeypatch.setattr(manager.supervisor, 'resources', lambda aid: usage)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        captured.update(manager=manager, aid=manager.registry.create(name, 'fixture', {}, identifier())['id'])
        return create_app(manager)
    serve_screens(page)
    hours = {'collection': {'played_hours': 9412, 'played_at_least': True}}
    places = {}
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        # A new adventure has no hours yet, and the first reading must not move its keys.
        for label, state, reason, summary in [
                ('new', 'stopped', None, {}), ('starting', 'starting', None, {}), ('running', 'running', None, hours),
                ('stop waits', 'running', None, {**hours, 'message': waiting}), ('stopping', 'stopping', None, hours),
                ('stopped', 'stopped', None, hours), ('failed', 'failed', error, hours),
                ('recovering', 'recovering', error, hours)]:
            captured['manager'].registry.transition(captured['aid'], state, 'test setup', error=reason, summary=summary)
            page.goto(url)
            card = page.locator('.adventure-card')
            expect(card.locator('.card-open > button')).to_have_count(4)
            box = card.bounding_box()
            keys = [button.bounding_box() for button in card.locator('.card-open > button').all()]
            places[label] = (round(box['height']), [tuple(round(key[side] - box.get(side, 0)) if side in 'xy' else round(key[side])
                                                          for side in ('x', 'y', 'width', 'height')) for key in keys])
            if reason or 'message' in summary:
                message = card.locator('.card-message')
                expect(message).to_be_visible()
                screen, note = card.locator('.card-screen').bounding_box(), message.bounding_box()
                assert note['y'] >= screen['y'] - 1 and note['y'] + note['height'] <= screen['y'] + screen['height'] + 1
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert len({str(place) for place in places.values()}) == 1, places


@pytest.mark.parametrize('width,theme', [(390, 'Dark'), (390, 'Light'), (1440, 'Dark'), (1440, 'Light')])
def test_card_actions_line_up_and_the_archive_is_its_own_view(page, tmp_path, monkeypatch, width, theme):
    usage = {'cpu_percent': 83.4, 'memory_bytes': 244 * 1048576, 'observed_speed': 2.3, 'speed_status': 'ready'}
    ids = {}
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        monkeypatch.setattr(manager.supervisor, 'resources', lambda aid: usage)
        manager.registry.add_rom('fixture', 'sha1', 'blue')
        for name, state, archived in [('Blue', 'running', False), ('Quiet Cove', 'stopped', False),
                                      ('The long way round to Cerulean Cave', 'failed', False), ('Shelved Red', 'stopped', True)]:
            row = manager.registry.create(name, 'fixture', {}, identifier())
            manager.registry.transition(row['id'], state, 'test setup', desired_state='running' if state == 'running' else 'stopped',
                                        error='The worker ended early' if state == 'failed' else None,
                                        summary={'collection': {'played_hours': 9412, 'played_at_least': True}})
            if archived:
                manager.registry.update(row['id'], archived=True)
            ids[name] = row['id']
        return create_app(manager)
    serve_screens(page)
    folder = Path('/tmp/pokesim-library-ui')
    folder.mkdir(exist_ok=True)
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url)
        page.get_by_role('button', name=theme, exact=True).click()
        selector = page.get_by_role('navigation', name='Library view')
        expect(selector.get_by_role('link')).to_have_text(['Adventures', 'Archived'])
        expect(selector.get_by_role('link', name='Adventures', exact=True)).to_have_attribute('aria-current', 'page')
        expect(page.get_by_role('checkbox', name='Show archived adventures')).to_have_count(0)
        # The selector is the Journal's filter keys; test_house_switches.py compares their type and place.
        expect(selector).to_have_class('filters')
        cards = page.locator('.adventure-card')
        expect(cards).to_have_count(3)
        expect(page.locator(f'[data-adventure-id="{ids["Shelved Red"]}"]')).to_have_count(0)
        expect(page.locator('[data-action="delete"]')).to_have_count(0)
        # Every card has the same four keys of one size. Only the first one's icon and name differ.
        long_name = 'The long way round to Cerulean Cave'
        for index, first in enumerate(('Stop Blue', 'Start Quiet Cove', f'Retry {long_name}')):
            expect(cards.nth(index).get_by_role('button').first).to_have_accessible_name(first)
            expect(cards.nth(index).get_by_role('button')).to_have_count(4)
        expect(page.locator('.adventure-card button:disabled')).to_have_count(0)
        offsets = []
        for index in range(3):
            card = cards.nth(index).bounding_box()
            row = [button.bounding_box() for button in cards.nth(index).locator('.card-open > button').all()]
            assert len({(round(box['y']), round(box['width']), round(box['height'])) for box in row}) == 1
            offsets.append([(round(box['x'] - card['x']), round(card['y'] + card['height'] - box['y'])) for box in row])
        assert offsets[0] == offsets[1] == offsets[2], offsets
        # The stopped card's name opens its status page.
        expect(cards.nth(1).get_by_role('link', name='Quiet Cove', exact=True)).to_have_attribute(
            'href', f'/games/{ids["Quiet Cove"]}/')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.evaluate('window.scrollTo(0, 0)')
        page.screenshot(path=str(folder / f'cards-{width}-{theme.lower()}.png'), full_page=True, animations='disabled')
        # Archived: only archived cards, with Restore and Delete. The pick is in the address, so reload and back keep it.
        selector.get_by_role('link', name='Archived', exact=True).click()
        expect(page).to_have_url(url + '/?view=archived')
        expect(selector.get_by_role('link', name='Archived', exact=True)).to_have_attribute('aria-current', 'page')
        expect(cards).to_have_count(1)
        shelved = page.locator(f'[data-adventure-id="{ids["Shelved Red"]}"]')
        expect(shelved.get_by_role('button', name='Restore', exact=True)).to_be_enabled()
        expect(shelved.get_by_role('button', name='Delete Shelved Red', exact=True)).to_be_enabled()
        expect(shelved.get_by_role('link', name='Shelved Red', exact=True)).to_have_attribute('href', f'/games/{ids["Shelved Red"]}/')
        expect(page.locator('#running-summary')).to_have_text('1 archived')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(folder / f'archived-{width}-{theme.lower()}.png'), full_page=True, animations='disabled')
        page.reload()
        expect(cards).to_have_count(1)
        expect(selector.get_by_role('link', name='Archived', exact=True)).to_have_attribute('aria-current', 'page')
        page.go_back()
        expect(page).to_have_url(url + '/')
        expect(cards).to_have_count(3)
        expect(selector.get_by_role('link', name='Adventures', exact=True)).to_have_attribute('aria-current', 'page')
        page.go_forward()
        expect(cards).to_have_count(1)
        # Restoring sends it back to Adventures, and the empty archive says so in one line.
        shelved.get_by_role('button', name='Restore', exact=True).click()
        expect(cards).to_have_count(0)
        expect(page.locator('#empty-archived')).to_have_text('No archived adventures.')
        expect(page.locator('#running-summary')).to_have_text('0 archived')
        expect(page.locator('#empty')).to_be_hidden()
