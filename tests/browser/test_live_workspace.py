"""Keep the live columns aligned and partner inspection separate from game input."""
from dataclasses import replace
import re

import pytest

from conftest import refused, resize

from pokesim import config
from test_flows import expect


@pytest.fixture
def live_game(game):
    url, store, emu, eid = game
    emu.snapshot = replace(emu.snapshot, party=tuple(
        replace(emu.snapshot.party[0], nick=f'PARTNER {index + 1}') for index in range(6)))
    original = emu.status

    def status():
        return {**original(), 'strategy': {'objective': {'title': 'Train the team'},
                                          'action': 'training', 'collection': {'version': 'red'}}}

    emu.status = status
    return url, emu


# The page loads once at a laptop's width and once at a phone's, then the window takes the others.
@pytest.mark.parametrize('widths', [(1280, 1600, 1100, 1000, 900, 800), (390, 640, 320)])
def test_live_columns_and_partner_details(page, live_game, widths):
    url, emu = live_game
    page.set_viewport_size({'width': widths[0], 'height': 900})
    page.goto(url)
    expect(page.locator('#party-count')).to_have_text('6 / 6')
    expect(page.locator('#objective')).to_have_text('Train the team')
    assert page.locator('.adventure-workspace, #route-map, #bag-items').count() == 0
    for index, width in enumerate(widths):
        resize(page, width, 900)
        check_columns(page, width)
        check_partner_details(page, emu, width, hp=12 + index)


def check_columns(page, width):
    game_box = page.locator('.game-card').bounding_box()
    team_box = page.locator('.watch-companions').bounding_box()
    trainer_box = page.locator('#journey-progress').bounding_box()
    plan_box = page.locator('#strategy-panel').bounding_box()
    if width >= 1280:
        # Side by side, the screen's housing tops out level with the first bay
        # and the stage and the party end on the same line.
        first_bay = page.locator('#party > li').first.bounding_box()
        last_bay = page.locator('#party > li').last.bounding_box()
        assert abs(page.locator('.bezel').bounding_box()['y'] - first_bay['y']) < 1, width
        assert abs(game_box['y'] + game_box['height'] - (last_bay['y'] + last_bay['height'])) < 1, width
        assert abs(game_box['x'] + game_box['width'] - team_box['x']) <= 32, width
    else:
        # Stacked, the party follows the stage.
        assert team_box['y'] >= game_box['y'] + game_box['height'], width
    if width <= 640:
        # A phone reads the current objective right under the screen, before the party.
        assert game_box['y'] + game_box['height'] <= plan_box['y'] < plan_box['y'] + plan_box['height'] <= team_box['y'], width
    else:
        # Wider, the plan is its own full-width row under both.
        assert plan_box['y'] >= max(game_box['y'] + game_box['height'], team_box['y'] + team_box['height']), width
    assert abs(plan_box['x'] - min(game_box['x'], team_box['x'])) < 1, width
    assert abs(plan_box['x'] + plan_box['width'] - max(game_box['x'] + game_box['width'], team_box['x'] + team_box['width'])) < 1, width
    # The trainer, badge and totals summary sits above the game and party panels.
    assert trainer_box['y'] + trainer_box['height'] <= min(game_box['y'], team_box['y']), width
    # The seen count is in plain sight beside Registered, whole inside its stat.
    seen = page.locator('#dex-seen')
    expect(seen).to_have_text(re.compile(r'^\d+ seen$'))
    seen_box = seen.bounding_box()
    stat_box = page.locator('.stat', has=seen).bounding_box()
    assert stat_box['x'] <= seen_box['x'] and seen_box['x'] + seen_box['width'] <= stat_box['x'] + stat_box['width'] + 0.5, width
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), width


def check_partner_details(page, emu, width, hp):
    team_height = page.locator('#team').bounding_box()['height']
    partner = page.get_by_role('button', name='View PARTNER 1 details')
    partner.click()
    expect(page.get_by_role('dialog')).to_be_visible()
    expect(page.locator('#mon-detail .lock-toggle')).to_be_visible()
    page.keyboard.press('ArrowUp')
    page.keyboard.press('z')
    assert emu.commands == []
    emu.snapshot = replace(emu.snapshot, party=(replace(emu.snapshot.party[0], hp=hp), *emu.snapshot.party[1:]))
    expect(page.locator('#mon-detail .pc-sum-meter').first).to_contain_text(f'{hp}/30')
    page.keyboard.press('Escape')
    expect(page.get_by_role('dialog')).to_be_hidden()
    expect(partner).to_be_focused()
    assert page.locator('#team').bounding_box()['height'] == team_height, width


def test_viewer_only_live_page_keeps_the_game_visible(page, live_game, monkeypatch):
    url, emu = live_game
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    page.goto(url)
    expect(page.locator('#take-control')).to_be_hidden()
    expect(page.locator('#screen')).to_be_visible()
    expect(page.locator('#party-count')).to_have_text('6 / 6')


def test_game_keys_play_only_while_the_screen_or_gamepad_has_focus(page, live_game):
    url, emu = live_game
    emu.press = lambda button: emu.commands.append(('press', button))
    page.goto(url)
    expect(page.locator('#party-count')).to_have_text('6 / 6')
    presses = lambda: [value for name, value in emu.commands if name == 'press']
    # Arrows and Shift on the page itself scroll and select, they do not play.
    page.keyboard.press('ArrowDown')
    page.keyboard.press('Shift')
    page.keyboard.press('z')
    # Nor from a text field, even one inside the gamepad.
    page.locator('#manual-controls').evaluate('(element) => element.open = true')
    page.locator('.pad-help').evaluate("(element) => element.insertAdjacentHTML('beforeend', '<input id=\"probe\" aria-label=\"Probe\">')")
    page.locator('#probe').focus()
    page.keyboard.press('ArrowUp')
    page.keyboard.press('Shift')
    page.wait_for_timeout(400)
    assert presses() == []

    def play(key, button):
        # Each press lands in the test's emulator, which the page cannot see, so poll it from here.
        count = len(presses())
        page.keyboard.press(key)
        for _ in range(100):
            if len(presses()) > count:
                break
            page.wait_for_timeout(50)
        assert presses()[count:] == [button]
    # The focused screen takes the keys.
    page.locator('#screen').focus()
    play('ArrowUp', 'up')
    play('z', 'a')
    play('Shift', 'select')
    # So does a focused gamepad button.
    page.locator('.controller [data-b="left"]').focus()
    play('ArrowLeft', 'left')
    expect(page.locator('#screen')).to_have_attribute('tabindex', '0')
    expect(page.locator('.keymap-note')).to_have_text('Keys play while the screen or this pad has focus. Click the screen first.')


@pytest.mark.parametrize('width,height', [(1920, 1080), (900, 700), (390, 844)])
def test_fullscreen_fills_viewport_without_stretching_picture(page, live_game, width, height):
    url, _ = live_game
    page.set_viewport_size({'width': width, 'height': height})
    page.goto(url)
    expect(page.locator('#screen img')).to_have_attribute('src', re.compile(r'.+'))
    page.locator('#fullscreen').click()
    expect(page.locator('#screen:fullscreen')).to_be_visible()
    well = page.locator('#screen').bounding_box()
    assert well['width'] == pytest.approx(width, abs=1)
    assert well['height'] == pytest.approx(height, abs=1)
    picture = page.locator('#screen img').bounding_box()
    assert picture['width'] <= width
    assert picture['height'] <= height
    assert page.locator('#screen img').evaluate('(image) => getComputedStyle(image).objectFit') == 'contain'
    page.evaluate('document.exitFullscreen()')
    expect(page.locator('#screen:fullscreen')).to_have_count(0)


# The test answers one download with a busy refusal.
@pytest.mark.expected_errors(*refused('/api/export-save', 409))
def test_download_save_and_busy_message(page, live_game, tmp_path):
    url, emu = live_game
    page.route('**/api/export-save', lambda route: route.fulfill(
        body=bytes(32768), content_type='application/octet-stream',
        headers={'Content-Disposition': 'attachment' + chr(59) + ' filename="Red.sav"'}))
    page.goto(url)
    with page.expect_download() as downloaded:
        page.get_by_role('button', name='Download .sav').click()
    download = downloaded.value
    assert download.suggested_filename == 'Red.sav'
    target = tmp_path / 'Red.sav'
    download.save_as(target)
    assert target.read_bytes() == bytes(32768)
    assert emu.commands == []
    page.unroute('**/api/export-save')
    page.route('**/api/export-save', lambda route: route.fulfill(
        status=409, json={'detail': 'Wait for the battle to finish.'}))
    page.get_by_role('button', name='Download .sav').click()
    expect(page.locator('#toast')).to_have_text('Wait for the battle to finish.')
    expect(page.get_by_role('button', name='Download .sav')).to_be_enabled()


def test_live_pause_resume_and_save_have_clear_actions(page, live_game):
    url, emu = live_game
    original = emu.status
    state = {'paused': False, 'manual_mode': False}
    emu.status = lambda: {**original(), **state}
    def command(name, value=None):
        emu.commands.append((name, value))
        if name == 'pause':
            state.update(paused=True, manual_mode=False)
        elif name == 'resume':
            state.update(paused=False, manual_mode=False)
    emu.command = command
    page.goto(url)
    # One play status, under the screen. No Live tag over it and no Running in the rail.
    status = page.locator('#control-mode')
    expect(status).to_have_text('AI is playing')
    expect(page.locator('#connection')).to_be_hidden()
    assert page.locator('#on-air-label, .on-air').count() == 0
    page.get_by_role('button', name='Pause', exact=True).click()
    expect(page.locator('#pause')).to_have_text('Resume')
    expect(status).to_have_text('Game paused')
    expect(page.locator('#connection')).to_be_hidden()
    page.get_by_role('button', name='Resume', exact=True).click()
    expect(page.locator('#pause')).to_have_text('Pause')
    assert emu.commands == [('pause', None), ('resume', None)]
    page.get_by_role('button', name='Save now', exact=True).click()
    expect(page.locator('#toast')).to_contain_text('Checkpoint save requested')
    assert emu.commands[-1] == ('save', None)


# The test refuses one speed change.
@pytest.mark.expected_errors(*refused('/api/control', 409))
def test_live_speed_changes_and_failed_updates(page, live_game):
    url, emu = live_game
    original = emu.status
    speed = [1]
    emu.status = lambda: {**original(), 'speed': speed[0]}
    def command(name, value=None):
        emu.commands.append((name, value))
        if name == 'speed':
            speed[0] = value
    emu.command = command
    page.goto(url)
    select = page.get_by_role('combobox', name='Simulation speed', exact=True)
    expect(select).to_have_value('1')
    # The speed key says what it sets in plain sight, not only in a tooltip.
    expect(page.locator('.live-speed-label')).to_be_visible()
    expect(page.locator('.live-speed-label')).to_have_text('Speed')
    select.select_option('4')
    expect(page.locator('#toast')).to_have_text('Simulation speed set to 4×.')
    assert emu.commands[-1] == ('speed', 4)
    select.select_option('0')
    expect(page.locator('#toast')).to_have_text('Simulation speed set to Max.')
    assert emu.commands[-1] == ('speed', 0)
    page.route('**/api/control', lambda route: route.fulfill(
        status=409, content_type='application/json', body='{"detail":"Adventure is busy"}'))
    select.select_option('16')
    expect(page.locator('#toast')).to_have_text('Adventure is busy')
    expect(select).to_have_value('0')
    expect(select).to_be_enabled()


def test_plan_action_reads_as_words_apart_from_the_tile_count(page, game):
    url, store, emu, eid = game
    original = emu.status
    emu.status = lambda: {**original(), 'strategy': {'objective': {'title': 'Train the team'}, 'visited_tiles': 31524,
                                                     'action': 'shortcut: choose_move', 'collection': {'version': 'red'}}}
    page.goto(url)
    expect(page.locator('.plan-meta')).to_have_text('Shortcut: choose move, 31,524 tiles explored')
