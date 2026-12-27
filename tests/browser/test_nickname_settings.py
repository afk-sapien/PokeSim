"""Global nickname customization through the real settings page."""
import pytest

from pokesim.app.manager import Manager, create_app
from conftest import refused, serve


# The library refuses the invalid prefix the test types.
@pytest.mark.expected_errors(*refused('/api/v1/settings', 409))
@pytest.mark.parametrize('width', [320, 1280])
def test_nickname_settings_save_reload_reset_and_validate(page, tmp_path, monkeypatch, width):
    from playwright.sync_api import expect
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        return create_app(manager)
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.goto(url + '/settings')
        edit = page.get_by_role('button', name='Edit nickname pool')
        edit.click()
        prefixes = page.get_by_label('Extra prefixes', exact=True)
        suffixes = page.get_by_label('Extra suffixes', exact=True)
        full_names = page.get_by_label('Extra full names', exact=True)
        prefixes.fill('chaos, spicy')
        suffixes.fill('goose\ngremlin')
        full_names.fill('velcro, sirbeans')
        shiny = page.get_by_label('Shiny prefixes', exact=True)
        perfect = page.get_by_label('Perfect suffixes', exact=True)
        expect(shiny).to_have_value('SHINY\nSTAR\nGLOW\nSPARK\nPRISM')
        shiny.fill('disco')
        perfect.fill('')
        page.locator('#nickname-dialog summary').filter(has_text='Built-in prefixes').click()
        page.get_by_label('MEAT', exact=True).uncheck()
        page.locator('#nickname-dialog summary').filter(has_text='Built-in full names').click()
        page.get_by_label('TAXFRAUD', exact=True).uncheck()
        assert page.locator('#nickname-form .sheet-foot button').evaluate_all('''buttons => buttons.every(button => {
            const bounds = button.getBoundingClientRect()
            const dialog = button.closest('dialog').getBoundingClientRect()
            return bounds.left >= dialog.left && bounds.right <= dialog.right
        })''')
        page.get_by_role('button', name='Save nickname settings').click()
        expect(page.locator('#nickname-dialog')).not_to_be_visible()
        page.reload()
        edit.click()
        expect(prefixes).to_have_value('CHAOS\nSPICY')
        expect(suffixes).to_have_value('GOOSE\nGREMLIN')
        expect(full_names).to_have_value('VELCRO\nSIRBEANS')
        expect(shiny).to_have_value('DISCO')
        expect(perfect).to_have_value('')
        page.locator('#nickname-dialog summary').filter(has_text='Built-in prefixes').click()
        expect(page.get_by_label('MEAT', exact=True)).not_to_be_checked()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert page.locator('#nickname-dialog').evaluate('(el) => el.scrollWidth <= el.clientWidth')
        prefixes.fill('bad!')
        page.get_by_role('button', name='Save nickname settings').click()
        expect(page.locator('#nickname-dialog .dialog-feedback')).to_contain_text('1 to 7 letters')
        page.get_by_role('button', name='Reset editor to defaults').click()
        expect(prefixes).to_have_value('')
        expect(full_names).to_have_value('')
        expect(shiny).to_have_value('SHINY\nSTAR\nGLOW\nSPARK\nPRISM')
        expect(perfect).to_have_value('ACE\nELITE\nPRIME\nGOD\nMAX')
        expect(page.get_by_label('MEAT', exact=True)).to_be_checked()
        page.get_by_role('button', name='Save nickname settings').click()
        # A reload before the save is answered cancels it.
        expect(page.locator('#nickname-dialog')).not_to_be_visible()
        page.reload()
        edit.click()
        expect(prefixes).to_have_value('')
        expect(full_names).to_have_value('')


@pytest.mark.parametrize('width', [390, 1280])
def test_settings_panels_are_one_full_width_column(page, tmp_path, monkeypatch, width):
    def factory(url):
        manager = Manager(tmp_path / 'library', url)
        monkeypatch.setattr(manager, 'start', lambda: None)
        return create_app(manager)
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 900})
        page.goto(url + '/settings')
        page.get_by_role('button', name='Edit nickname pool').wait_for()
        layout = page.evaluate('''() => {
            const view = document.querySelector('[data-view="settings"]')
            const box = view.getBoundingClientRect()
            // Account panels stay hidden without accounts.
            const panels = [...view.querySelectorAll('section.panel:not([hidden])')].map(panel => panel.getBoundingClientRect())
            return {container: box.width, left: box.left, widths: panels.map(rect => rect.width),
                    lefts: panels.map(rect => rect.left), tops: panels.map(rect => rect.top),
                    overflow: document.documentElement.scrollWidth > innerWidth}
        }''')
        assert len(layout['widths']) >= 7
        assert all(abs(w - layout['container']) <= 3 for w in layout['widths']), layout
        assert all(abs(x - layout['left']) <= 3 for x in layout['lefts']), layout
        assert layout['tops'] == sorted(set(layout['tops'])), layout
        assert not layout['overflow']
