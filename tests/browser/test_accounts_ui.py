"""Account settings in a real browser: change your password, and share an adventure with a role."""
import pytest

from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from conftest import refused, serve

OLD = 'first fixture password'
NEW = 'second fixture password'


def library(tmp_path, monkeypatch, before_accounts=lambda manager: None):
    for name in ('AUTH', 'OIDC_ISSUER', 'AUTH_PROXY_HEADER', 'DISABLE_PASSWORD_LOGIN'):
        monkeypatch.delenv(name, raising=False)
    holder = {}

    def factory(url):
        manager = Manager(tmp_path / 'library', url, auth='accounts')
        monkeypatch.setattr(manager, 'start', lambda: None)
        before_accounts(manager)
        admin = manager.auth.create_user('admin', OLD, role='admin')
        manager.bind_library_owner(admin['id'])
        holder['manager'] = manager
        return create_app(manager)
    return factory, holder


def log_in(page, url, name, password):
    from playwright.sync_api import expect
    page.goto(url + '/login?next=/settings')
    page.get_by_label('Username').fill(name)
    page.get_by_label('Password', exact=True).fill(password)
    page.get_by_role('button', name='Log in').click()
    expect(page).to_have_url(url + '/settings')


@pytest.mark.parametrize('wanted', ['/%09/elsewhere.test', '/%0d/elsewhere.test', '/%0a/elsewhere.test',
                                    '/.//elsewhere.test'])
def test_logging_in_stays_on_this_site_whatever_next_says(page, tmp_path, monkeypatch, wanted):
    from playwright.sync_api import expect
    factory, _ = library(tmp_path, monkeypatch)
    page.route('**://elsewhere.test/**', lambda route: route.fulfill(body='elsewhere', content_type='text/plain'))
    with serve(factory) as url:
        page.goto(url + '/login?next=' + wanted)
        page.get_by_label('Username').fill('admin')
        page.get_by_label('Password', exact=True).fill(OLD)
        page.get_by_role('button', name='Log in').click()
        expect(page).to_have_url(url + '/')


def test_a_login_sent_before_the_session_arrives_still_logs_in(page, tmp_path, monkeypatch):
    """A password manager can submit the form before the page has its CSRF token.

    The page's first session is held until the form is sent, so a login that posts at once goes out
    with no token and is refused with "Reload this page". The login waits for the session instead.
    """
    from playwright.sync_api import expect
    factory, _ = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        held = []
        page.route(lambda address: address.endswith('/api/v1/session'),
                   lambda route: route.continue_() if held else held.append(route))
        page.goto(url + '/login?next=/settings')
        page.get_by_label('Username').fill('admin')
        page.get_by_label('Password', exact=True).fill(OLD)
        page.get_by_role('button', name='Log in').click()
        expect(page.get_by_role('button', name='Log in')).to_be_disabled()
        held[0].continue_()
        expect(page).to_have_url(url + '/settings')


# The library refuses the wrong current password the test types.
@pytest.mark.expected_errors(*refused('/api/v1/auth/password', 401))
@pytest.mark.parametrize('width', [390, 1280])
def test_change_password_from_settings(page, tmp_path, monkeypatch, width):
    from playwright.sync_api import expect
    factory, _ = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        page.set_viewport_size({'width': width, 'height': 900})
        log_in(page, url, 'admin', OLD)
        result = page.locator('#password-result')
        page.get_by_label('Current password').fill('not the password')
        page.get_by_label('New password', exact=True).fill(NEW)
        page.get_by_label('New password again').fill(NEW)
        page.get_by_role('button', name='Change password').click()
        expect(result).to_have_text('Your current password is wrong')
        page.get_by_label('New password again').fill(NEW + ' typo')
        page.get_by_label('Current password').fill(OLD)
        page.get_by_role('button', name='Change password').click()
        expect(result).to_have_text('The two new passwords do not match.')
        page.get_by_label('New password again').fill(NEW)
        page.get_by_role('button', name='Change password').click()
        expect(result).to_contain_text('Password changed')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.context.clear_cookies()
        log_in(page, url, 'admin', NEW)


def test_share_an_adventure_with_a_role(page, tmp_path, monkeypatch):
    from playwright.sync_api import expect
    factory, holder = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        manager = holder['manager']
        manager.registry.add_rom('fixture', 'sha1', 'red')
        admin = manager.auth.user_by_name('admin')
        manager.registry.create('Red', 'fixture', {}, identifier(), owner=admin['id'])
        bob = manager.auth.create_user('bob', OLD)
        log_in(page, url, 'admin', OLD)
        page.locator('#share-adventure').select_option(label='Red')
        page.locator('#share-person').select_option(label='bob (bob)')
        page.locator('#share-role').select_option('player')
        page.get_by_role('button', name='Share', exact=True).click()
        expect(page.locator('#share-watchers')).to_contain_text('bob can play.')
        page.get_by_label('What bob can do').select_option('manager')
        expect(page.locator('#share-watchers')).to_contain_text('bob can manage.')
        aid = manager.registry.adventures()[0]['id']
        assert manager.auth.grants_for(bob['id']) == {aid: 'manager'}


def test_the_old_view_link_replacement_ends_when_the_days_field_says(page, tmp_path, monkeypatch):
    import time
    from playwright.sync_api import expect

    def old_adventure(manager):
        manager.registry.add_rom('fixture', 'sha1', 'red')
        manager.registry.create('Old Red', 'fixture', {}, identifier())
    factory, holder = library(tmp_path, monkeypatch, before_accounts=old_adventure)
    with serve(factory) as url:
        log_in(page, url, 'admin', OLD)
        page.locator('#share-adventure').select_option(label='Old Red')
        expect(page.locator('#share-legacy-note')).to_contain_text('stopped working when accounts turned on')
        page.get_by_label('Link open for days, 0 for no end').fill('3')
        page.get_by_role('button', name='Make a link', exact=True).click()
        expect(page.locator('#share-links')).to_contain_text('open until')
        expect(page.locator('#share-links')).not_to_contain_text('no end date')
        expect(page.locator('#share-legacy')).to_be_hidden()
        manager = holder['manager']
        [share] = manager.auth.shares(manager.registry.adventures()[0]['id'])
        assert 3 * 86400 - 60 < share['expires'] - time.time() <= 3 * 86400


def test_settings_still_draw_when_the_session_arrives_before_accounts_js(page, tmp_path, monkeypatch):
    """On a slow load library.js sends the session before the deferred accounts.js and inbox.js run.

    accounts.js is held until the session event has gone, so both scripts start after it. They
    still draw Sharing and the Inbox button from the session library.js kept.
    """
    from playwright.sync_api import expect
    factory, holder = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        manager = holder['manager']
        manager.registry.add_rom('fixture', 'sha1', 'red')
        admin = manager.auth.user_by_name('admin')
        manager.registry.create('Red', 'fixture', {}, identifier(), owner=admin['id'])
        page.add_init_script("document.addEventListener('pokesim:session', () => { window.sessionSent = true })")
        held = []
        page.route(lambda address: '/static/accounts.js' in address, lambda route: held.append(route))
        log_in(page, url, 'admin', OLD)
        page.wait_for_function('() => window.sessionSent === true')
        assert len(held) == 1
        held[0].continue_()
        expect(page.locator('#sharing-panel')).to_be_visible()
        expect(page.locator('#share-adventure option', has_text='Red')).to_have_count(1)
        expect(page.locator('#inbox-open')).to_be_visible()


def test_set_running_limits_from_settings(page, tmp_path, monkeypatch):
    from playwright.sync_api import expect
    factory, holder = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        log_in(page, url, 'admin', OLD)
        expect(page.locator('#caps-panel')).to_be_visible()
        expect(page.locator('#caps-summary')).to_contain_text('per member suits this machine')
        page.get_by_label('Server limit, blank for none').fill('3')
        page.get_by_label('Per member, blank for none').fill('1')
        page.get_by_role('button', name='Save limits').click()
        expect(page.locator('#caps-result')).to_have_text('Limits saved.')
        assert holder['manager'].running_caps() == {'server': 3, 'member': 1}


def test_give_an_adventure_away_in_two_clicks(page, tmp_path, monkeypatch):
    from playwright.sync_api import expect
    factory, holder = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        manager = holder['manager']
        manager.registry.add_rom('fixture', 'sha1', 'red')
        admin = manager.auth.user_by_name('admin')
        red = manager.registry.create('Red', 'fixture', {}, identifier(), owner=admin['id'])
        bob = manager.auth.create_user('bob', OLD)
        log_in(page, url, 'admin', OLD)
        page.locator('#share-adventure').select_option(label='Red')
        page.locator('#transfer-person').select_option(label='bob (bob)')
        page.get_by_role('button', name='Give away').click()
        expect(page.locator('#share-result')).to_contain_text('will own this adventure')
        assert manager.registry.adventure(red['id'])['owner_id'] == admin['id']
        page.get_by_role('button', name='Confirm give away').click()
        expect(page.locator('#share-result')).to_have_text('bob (bob) owns it now.')
        assert manager.registry.adventure(red['id'])['owner_id'] == bob['id']


def test_delete_a_user_and_archive_their_adventure(page, tmp_path, monkeypatch):
    from playwright.sync_api import expect
    factory, holder = library(tmp_path, monkeypatch)
    with serve(factory) as url:
        manager = holder['manager']
        monkeypatch.setattr(manager, 'background', lambda function, *args: None)
        manager.registry.add_rom('fixture', 'sha1', 'red')
        bob = manager.auth.create_user('bob', OLD)
        blue = manager.registry.create('Blue', 'fixture', {}, identifier(), owner=bob['id'])
        log_in(page, url, 'admin', OLD)
        row = page.locator('#people-list li', has_text='(bob)')
        row.get_by_role('button', name='Delete user').click()
        expect(row.get_by_label('New owner of Blue')).to_have_value('archive')
        row.get_by_role('button', name='Delete bob').click()
        expect(page.locator('#people-result')).to_have_text('bob was deleted.')
        expect(page.locator('#people-list')).not_to_contain_text('(bob)')
        kept = manager.registry.adventure(blue['id'])
        assert kept['archived'] and kept['owner_id'] == manager.auth.user_by_name('admin')['id']
        assert manager.auth.user(bob['id']) is None
