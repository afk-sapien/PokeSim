"""Exercise browser behavior against the real HTTP routes and persisted preferences."""
import re

import pytest

from pokesim import config
from conftest import refused


def expect(value):
    from playwright.sync_api import expect as assertion
    return assertion(value)


def test_the_auto_theme_follows_the_system_and_a_chosen_theme_stays(page, game):
    url, _, _, _ = game
    root = page.locator('html')
    auto, light = (page.locator(f'[data-theme-choice="{theme}"]') for theme in ('auto', 'light'))
    page.emulate_media(color_scheme='dark')
    page.goto(url + '/journal')
    expect(root).to_have_css('color-scheme', 'dark')
    expect(auto).to_have_attribute('aria-pressed', 'true')
    page.emulate_media(color_scheme='light')
    expect(root).to_have_css('color-scheme', 'light')
    page.emulate_media(color_scheme='dark')
    light.click()
    page.reload()
    expect(root).to_have_css('color-scheme', 'light')
    expect(light).to_have_attribute('aria-pressed', 'true')
    auto.click()
    expect(root).to_have_css('color-scheme', 'dark')


@pytest.mark.parametrize('width', [1280, 390])
def test_pc_popup_locks_a_pokemon_and_the_lock_persists_even_when_trading_is_offline(page, game, width):
    url, store, emu, _ = game
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(url + '/pc?scope=all')
    bud = page.locator('#pc-grid .pc-mon').filter(has_text='BUD')
    expect(bud.locator('.pc-lock')).to_have_count(0)
    bud.click()
    link = page.locator('#pc-trade-action').get_by_role('link', name='Trade', exact=True)
    expect(link).to_have_attribute('href', re.compile(r'/trading\?tab=trade&mon=.+'))
    lock = page.locator('#pc-detail .lock-toggle')
    expect(lock).to_have_text('Tradeable')
    expect(lock).to_have_attribute('data-locked', 'false')
    lock.focus()
    page.keyboard.press('Enter')
    expect(lock).to_have_text('Locked')
    expect(lock).to_have_attribute('data-locked', 'true')
    expect(page.locator('#pc-detail .lock-note')).to_have_count(0)
    assert any(value['state'] == 'locked' for value in store.trade_preferences().values())
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.locator('#pc-detail .close-detail').click()
    expect(bud.locator('.pc-lock')).to_have_count(1)
    expect(bud).to_have_attribute('aria-label', re.compile('locked, never traded automatically'))
    page.reload()
    bud.click()
    expect(lock).to_have_text('Locked')
    page.keyboard.press('Escape')
    bud.click()
    lock.click()
    expect(lock).to_have_text('Tradeable')
    expect(page.locator('#pc-detail .lock-note')).to_have_count(0)
    assert all(value['state'] != 'locked' for value in store.trade_preferences().values())


def test_viewers_cannot_lock(page, game, monkeypatch):
    url, store, emu, _ = game
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    page.goto(url + '/pc?scope=all')
    page.locator('#pc-grid .pc-mon').filter(has_text='FERN').click()
    lock = page.locator('#pc-detail .lock-toggle')
    expect(lock).to_be_disabled()
    expect(lock).to_have_attribute('title', 'Only the owner can lock Pokémon.')
    assert emu.commands == []


@pytest.mark.expected_errors(*refused('/api/control', 409))
def test_rewind_rejection_keeps_event_page_and_retry_navigates(page, game):
    url, store, emu, eid = game
    page.goto(f'{url}/events/{eid}')
    button = page.get_by_role('button', name='Rewind the live game to this moment')
    expect(button).to_be_visible()
    # A hold can begin after the page was rendered.
    store.set('trade_hold', {'id': '123'})
    dialog = page.get_by_role('dialog', name='Rewind to this moment?')
    button.click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text('Everything it did after that is lost')
    expect(dialog.get_by_role('button', name='Keep playing')).to_be_focused()
    page.keyboard.press('Escape')
    expect(dialog).to_be_hidden()
    expect(button).to_be_focused()
    button.click()
    dialog.get_by_role('button', name='Keep playing').click()
    expect(dialog).to_be_hidden()
    assert emu.commands == []
    button.click()
    dialog.get_by_role('button', name='Rewind and lose progress').click()
    expect(page.get_by_role('alert')).to_contain_text('holding this adventure')
    assert page.url == f'{url}/events/{eid}' and emu.commands == []
    store.set('trade_hold', None)
    emu.replace_game = lambda name, value=None, before=None, since=None: 'The game could not be saved first.'
    button.click()
    dialog.get_by_role('button', name='Rewind and lose progress').click()
    expect(page.get_by_role('alert')).to_contain_text('could not be saved')
    assert page.url == f'{url}/events/{eid}' and emu.commands == []
    del emu.replace_game
    button.click()
    dialog.get_by_role('button', name='Rewind and lose progress').click()
    page.wait_for_url(url + '/')
    assert emu.commands == [('load_state', f'event-{eid}.state')]
