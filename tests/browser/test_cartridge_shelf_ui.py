"""The Settings cartridge shelf and the game picker in New adventure, in real Chromium."""
import hashlib

import pytest

from pokecore import cartridges
from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from conftest import refused, resize, serve


JOHTO = {'gold', 'silver', 'crystal'}


def synthetic(version):
    """A made-up image that stands in for a real cartridge."""
    return f'synthetic {version} cartridge for browser tests'.encode() * 64


@pytest.fixture
def library(tmp_path, monkeypatch):
    fake = tuple(cartridges.Cartridge(version, 2 if version in JOHTO else 1, hashlib.sha1(synthetic(version)).hexdigest(),
                                      f'Pokémon {version.capitalize()}',
                                      cartridges.JOHTO_STARTERS if version in JOHTO
                                      else cartridges.YELLOW_STARTERS if version == 'yellow' else cartridges.KANTO_STARTERS)
                 for version in cartridges.SLOTS)
    monkeypatch.setattr(cartridges, 'CARTRIDGES', fake)
    managers = []

    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        monkeypatch.setattr(manager.assets, 'install_portraits_quietly', lambda raw: 0)
        managers.append(manager)
        return create_app(manager)
    with serve(factory) as url:
        yield url, managers[0]


def no_sideways_scroll(page):
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'page scrolls sideways'


# Elements with one top edge are one row of the grid.
ROWS = """(selector) => {
  const rows = {}
  for (const node of document.querySelectorAll(selector)) {
    const box = node.getBoundingClientRect()
    if (!box.width) continue
    const top = Math.round(node.closest('.cartridge-slot, .game-card').getBoundingClientRect().top)
    ;(rows[top] = rows[top] || []).push({top: Math.round(box.top * 10) / 10, height: Math.round(box.height * 10) / 10,
      clipped: node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1})
  }
  return Object.values(rows)
}"""


def assert_even_keys(page):
    rows = page.evaluate(ROWS, '.cartridge-actions > :first-child')
    assert rows and sum(map(len, rows)) == 6
    for row in rows:
        assert len({item['top'] for item in row}) == 1, row
    keys = [item for row in page.evaluate(ROWS, '.cartridge-actions .key') for item in row]
    assert len({item['height'] for item in keys}) == 1, keys
    assert not any(item['clipped'] for item in keys), keys


def test_an_admin_fills_the_library_shelf_and_a_member_plays_from_it(page, library, tmp_path, monkeypatch):
    from playwright.sync_api import expect
    from test_accounts_ui import OLD, library as accounts
    from test_inbox_ui import log_in
    factory, holder = accounts(tmp_path / 'accounts', monkeypatch)
    with serve(factory) as url:
        manager = holder['manager']
        monkeypatch.setattr(manager.assets, 'install_portraits_quietly', lambda raw: 0)
        manager.auth.create_user('bob', OLD)
        page.set_viewport_size({'width': 390, 'height': 900})
        log_in(page, url, 'admin')
        page.goto(f'{url}/settings#cartridges')
        upload(page, 'blue', rom_file('blue'))
        expect(page.locator('#cartridge-blue')).to_have_attribute('data-state', 'installed')
        expect(page.locator('#cartridge-blue')).to_contain_text('Pokémon Blue added')
        no_sideways_scroll(page)
        page.context.clear_cookies()
        log_in(page, url, 'bob')
        page.goto(f'{url}/settings')
        expect(page.locator('#account-panel')).to_be_visible()
        expect(page.locator('#cartridges')).to_be_hidden()
        page.goto(url)
        page.locator('#new-adventure:visible, #empty-create:visible').first.click()
        dialog = page.locator('#create-dialog')
        expect(dialog.locator('.game-card[data-version="blue"] input')).to_be_checked()
        expect(dialog.locator('.game-card[data-version="red"]')).to_contain_text('Not in the Library')
        expect(dialog.locator('a[href^="/settings"]:visible')).to_have_count(0)


def test_the_application_pages_hold_only_a_title_and_no_rom_hash(page, library):
    from playwright.sync_api import expect
    url = library[0]
    page.goto(f'{url}/settings#cartridges')
    upload(page, 'red', rom_file('red'))
    expect(page.locator('#cartridge-red .cartridge-facts dt')).to_have_text(['Size', 'Added'])
    expect(page.locator('#item-artwork-state')).not_to_have_text('Loading artwork settings…')
    expect(page.locator('#item-artwork-feedback')).to_have_text('')
    for path, title in (('/settings', 'Settings'), ('/notifications', 'Notifications'), ('/', 'Your adventure library')):
        page.goto(url + path)
        expect(page.locator('.page-title:visible')).to_have_text(title)


def rom_file(version, name=None):
    return {'name': name or f'{version}.gb', 'mimeType': 'application/octet-stream', 'buffer': synthetic(version)}


def upload(page, version, payload):
    with page.expect_file_chooser() as chooser:
        page.locator(f'#cartridge-{version} [data-cartridge-upload]').click()
    chooser.value.set_files(payload)


@pytest.mark.expected_errors(*refused('/api/v1/cartridges?slot=crystal', 409))
@pytest.mark.parametrize('width', [320, 768, 1280])
def test_shelf_places_uploads_by_hash_and_rejects_unknown_files(page, library, width):
    from playwright.sync_api import expect
    url, manager = library
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(f'{url}/settings#cartridges')
    grid = page.locator('#cartridge-grid')
    expect(grid.locator('.cartridge-slot')).to_have_count(6)
    names = grid.locator('.cartridge-name').all_inner_texts()
    assert [name.lower() for name in names] == [f'pokémon {game}' for game in ('red', 'blue', 'yellow', 'gold', 'silver', 'crystal')]
    expect(page.locator('#cartridge-yellow')).not_to_contain_text('Coming in this release')
    expect(page.locator('#cartridge-yellow [data-cartridge-upload]')).to_be_visible()
    no_sideways_scroll(page)

    upload(page, 'red', rom_file('red'))
    red = page.locator('#cartridge-red')
    expect(red).to_have_attribute('data-state', 'installed')
    expect(red).to_contain_text('Pokémon Red added')
    expect(red).to_contain_text('KiB')

    upload(page, 'gold', rom_file('silver', 'mystery.gbc'))
    silver = page.locator('#cartridge-silver')
    expect(silver).to_have_attribute('data-state', 'installed')
    expect(silver).to_contain_text('not Pokémon Gold, so it went into the Silver slot')
    expect(page.locator('#cartridge-gold')).to_have_attribute('data-state', 'empty')
    expect(page.locator('#cartridge-gold')).to_contain_text('It went into the Silver slot')

    upload(page, 'crystal', {'name': 'notes.gb', 'mimeType': 'application/octet-stream', 'buffer': b'not a game at all' * 40})
    crystal = page.locator('#cartridge-crystal')
    expect(crystal.locator('.cartridge-feedback.is-error')).to_contain_text('This file is not a game PokeSim can play')
    expect(crystal).to_contain_text('Red, Blue, Yellow, Gold, Silver or Crystal')
    expect(crystal).to_have_attribute('data-state', 'empty')
    expect(page.locator('#notice')).to_be_hidden()
    assert_even_keys(page)
    assert sorted(row['version'] for row in manager.registry.roms()) == ['red', 'silver']
    no_sideways_scroll(page)


def test_drop_onto_any_slot_lands_in_the_right_one(page, library):
    from playwright.sync_api import expect
    url, manager = library
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(f'{url}/settings')
    expect(page.locator('#cartridge-red')).to_have_attribute('data-state', 'empty')
    handle = page.evaluate_handle("""bytes => {
      const data = new DataTransfer()
      data.items.add(new File([new Uint8Array(bytes)], 'crystal.gbc'))
      return data
    }""", list(synthetic('crystal')))
    page.locator('#cartridge-red').dispatch_event('dragover', {'dataTransfer': handle})
    expect(page.locator('#cartridge-red')).to_have_class('cartridge-slot is-dragging')
    page.locator('#cartridge-red').dispatch_event('drop', {'dataTransfer': handle})
    expect(page.locator('#cartridge-crystal')).to_have_attribute('data-state', 'installed')
    expect(page.locator('#cartridge-red')).to_have_attribute('data-state', 'empty')
    assert [row['version'] for row in manager.registry.roms()] == ['crystal']


@pytest.mark.parametrize('width', [320, 1280])
def test_new_adventure_with_no_one_and_many_cartridges(page, library, width):
    from playwright.sync_api import expect
    url, manager = library
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url)
    expect(page.locator('#empty-needs-cartridge')).to_be_visible()
    expect(page.locator('#empty-needs-cartridge')).to_contain_text('Add a game cartridge first')
    no_sideways_scroll(page)
    page.get_by_role('button', name='+ New adventure', exact=True).click()
    dialog = page.get_by_role('dialog', name='New adventure')
    expect(dialog.locator('#create-needs-cartridge')).to_be_visible()
    expect(dialog.locator('#create-needs-cartridge')).to_contain_text('Add a game cartridge first')
    expect(dialog.get_by_role('button', name='Create adventure', exact=True)).to_be_hidden()
    assert dialog.evaluate('node => node.scrollWidth <= node.clientWidth')
    dialog.locator('#create-add-cartridge').click()
    page.wait_for_url('**/settings#cartridges')
    expect(page.locator('#cartridge-red')).to_be_visible()

    manager.assets.add_cartridge(synthetic('gold'))
    page.goto(url)
    expect(page.locator('#empty-ready')).to_be_visible()
    page.get_by_role('button', name='+ New adventure', exact=True).click()
    expect(dialog).to_be_visible()
    gold = dialog.get_by_role('radio', name='Pokémon Gold')
    expect(gold).to_be_checked()
    expect(dialog.locator('.game-card.is-missing')).to_have_count(5)
    expect(dialog.locator('.game-card[data-version="red"] a')).to_have_attribute('href', '/settings#cartridge-red')
    assert dialog.locator('#starter option').all_inner_texts() == ['Surprise me', 'Chikorita', 'Cyndaquil', 'Totodile']
    assert dialog.evaluate('node => node.scrollWidth <= node.clientWidth')
    dialog.get_by_label('Start this adventure now', exact=True).uncheck()
    dialog.get_by_role('button', name='Create adventure', exact=True).click()
    expect(dialog).not_to_be_visible()
    first, = manager.registry.adventures()
    assert first['rom_id'] == hashlib.sha256(synthetic('gold')).hexdigest()

    manager.assets.add_cartridge(synthetic('blue'))
    manager.assets.add_cartridge(synthetic('crystal'))
    page.get_by_role('button', name='+ New adventure', exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role('radio')).to_have_count(3)
    for name in ('Pokémon Blue', 'Pokémon Gold', 'Pokémon Crystal'):
        expect(dialog.get_by_role('radio', name=name)).not_to_be_checked()
    dialog.get_by_label('Adventure name', exact=True).fill('Kanto again')
    dialog.get_by_label('Start this adventure now', exact=True).uncheck()
    dialog.get_by_role('button', name='Create adventure', exact=True).click()
    expect(dialog.locator('.dialog-feedback')).to_contain_text('Choose the game')
    dialog.locator('.game-card[data-version="blue"]').click()
    expect(dialog.get_by_role('radio', name='Pokémon Blue')).to_be_checked()
    assert dialog.locator('#starter option').all_inner_texts() == ['Surprise me', 'Bulbasaur', 'Charmander', 'Squirtle']
    dialog.locator('#starter').select_option('squirtle')
    heights = {card.bounding_box()['height'] for card in dialog.locator('.game-card').all()}
    assert len(heights) == 1, heights
    assert dialog.evaluate('node => node.scrollWidth <= node.clientWidth')
    dialog.get_by_role('button', name='Create adventure', exact=True).click()
    expect(dialog).not_to_be_visible()
    second = next(row for row in manager.registry.adventures() if row['name'] == 'Kanto again')
    assert second['rom_id'] == hashlib.sha256(synthetic('blue')).hexdigest()
    assert second['settings']['starter'] == 'squirtle'
    no_sideways_scroll(page)


def test_remove_is_confirmed_and_blocked_while_an_adventure_uses_it(page, library):
    from playwright.sync_api import expect
    url, manager = library
    red = manager.assets.add_cartridge(synthetic('red'))['rom']
    manager.assets.add_cartridge(synthetic('blue'))
    manager.registry.create('Pallet run', red['id'], {'starter': 'random'}, identifier())
    page.set_viewport_size({'width': 390, 'height': 900})
    page.goto(f'{url}/settings')
    page.locator('#cartridge-red [data-cartridge-remove]').click()
    dialog = page.locator('#cartridge-remove-dialog')
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text('Pokémon Red is in use')
    expect(dialog).to_contain_text('Pallet run')
    expect(dialog.locator('#cartridge-remove-confirm')).to_be_disabled()
    dialog.get_by_role('button', name='Keep cartridge').click()
    expect(page.locator('#cartridge-red')).to_have_attribute('data-state', 'installed')

    page.locator('#cartridge-blue [data-cartridge-remove]').click()
    expect(dialog).to_contain_text('Remove Pokémon Blue?')
    dialog.locator('#cartridge-remove-confirm').click()
    expect(dialog).not_to_be_visible()
    expect(page.locator('#cartridge-blue')).to_have_attribute('data-state', 'empty')
    assert [row['version'] for row in manager.registry.roms()] == ['red']


def test_shelf_is_whole_rows_and_the_rail_fits(page, library):
    from playwright.sync_api import expect
    url, _ = library
    page.goto(f'{url}/settings#cartridges')
    slots = page.locator('#cartridge-grid .cartridge-slot')
    expect(slots).to_have_count(6)
    for width in [320, 390, 600, 601, 768, 860, 861, 1024, 1139, 1140, 1280, 1920]:
        resize(page, width, 900)
        tops = slots.evaluate_all('(slots) => slots.map(slot => Math.round(slot.getBoundingClientRect().top))')
        rows = sorted(set(tops))
        assert len(rows) in (1, 2, 3, 6) and all(tops.count(top) == 6 // len(rows) for top in rows), (width, tops)
        # The Library rail keeps its three tabs beside the brand down to 861px.
        rail = page.locator('.rail').bounding_box()['height']
        assert (rail < 70) == (width > 860), (width, rail)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), f'page scrolls sideways at {width}'
