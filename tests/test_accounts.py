"""Accounts: setup, login, invites, who sees and controls which adventure, share links and sign-in providers."""
import ipaddress
import os
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from argon2 import DEFAULT_MEMORY_COST, DEFAULT_PARALLELISM, DEFAULT_TIME_COST, PasswordHasher, extract_parameters
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import httpx
import pytest

from pokesim.app import manager as manager_module
from pokesim.app import policy
from pokesim.app.accounts import USER_LOCKOUT
from pokesim.app.auth import Limiter
from pokesim.app.cli import reset_password, run
from pokesim.app.manager import Manager, create_app
from pokesim.app.providers import OIDC, ProxyAuth, forwarded_client, proxy_networks
from pokesim.app.registry import identifier

PASSWORD = 'correct horse battery'
FULL_COST_HASH = 'full cost hash'


class Library:
    def __init__(self, manager, app, client, forwarded):
        self.manager, self.app, self.client, self.forwarded = manager, app, client, forwarded

    def browser(self):
        """Another browser on the same app, with its own cookies."""
        client = TestClient(self.app)
        client.headers['X-PokeSim-CSRF'] = client.get('/api/v1/session').json()['csrf_token']
        return client

    def user(self, name, role='member', **options):
        return self.manager.auth.create_user(name, PASSWORD, role=role, **options)

    def login(self, name, password=PASSWORD):
        client = self.browser()
        response = client.post('/api/v1/auth/login', json={'username': name, 'password': password})
        assert response.status_code == 200, response.text
        client.headers['X-PokeSim-CSRF'] = response.json()['csrf_token']
        return client

    def adventure(self, name, owner):
        row = self.manager.registry.create(name, 'fixture', {}, identifier(), owner=owner['id'])
        self.manager.registry.transition(row['id'], 'running', 'test setup')
        return row['id']


@pytest.fixture
def library(request, tmp_path, monkeypatch):
    """A Library with accounts on. Passwords take a cheap hash, unless a test passes FULL_COST_HASH."""
    for name in ('AUTH', 'OIDC_ISSUER', 'AUTH_PROXY_HEADER', 'DISABLE_PASSWORD_LOGIN'):
        monkeypatch.delenv(name, raising=False)
    if getattr(request, 'param', None) != FULL_COST_HASH:
        monkeypatch.setattr('pokesim.app.auth.PasswordHasher',
                            lambda: PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
    manager = Manager(tmp_path, 'http://testserver', auth='accounts')
    monkeypatch.setattr(manager, 'start', lambda: None)
    manager.registry.add_rom('fixture', 'sha1', 'red')
    forwarded = []

    async def worker(request):
        forwarded.append(request)
        return httpx.Response(200, json={'ok': True})

    original_client = httpx.AsyncClient
    monkeypatch.setattr('pokesim.app.manager.httpx.AsyncClient',
                        lambda **kwargs: original_client(transport=httpx.MockTransport(worker), **kwargs))
    monkeypatch.setattr(manager.supervisor, 'child',
                        lambda aid: SimpleNamespace(url='http://127.0.0.1:12345', token='private-worker-token',
                                                    request=lambda *args, **kwargs: {'ok': True}))
    app = create_app(manager)
    with TestClient(app) as client:
        client.headers['X-PokeSim-CSRF'] = client.get('/api/v1/session').json()['csrf_token']
        yield Library(manager, app, client, forwarded)


@pytest.fixture
def meanwhile(monkeypatch):
    """Queue a change that runs while the next request body streams, after the access middleware
    read who is asking and before the handler acts."""
    from starlette.requests import Request
    stream = Request.stream
    changes = []

    async def streaming(self):
        while changes:
            changes.pop(0)()
        async for chunk in stream(self):
            yield chunk
    monkeypatch.setattr(Request, 'stream', streaming)
    return changes.append


@pytest.fixture
def people(library):
    """An admin, two members, and one adventure for each member."""
    admin = library.user('admin', 'admin')
    library.manager.bind_library_owner(admin['id'])
    alice, bob = library.user('alice'), library.user('bob')
    return SimpleNamespace(admin=admin, alice=alice, bob=bob,
                           red=library.adventure('Red', alice), blue=library.adventure('Blue', bob))


@pytest.fixture
def clock(monkeypatch):
    """Holds the accounts clock still until a test moves ``clock.now``.

    The fifth failure locks a key for one second, so on the wall clock a slow runner can reach the
    next request after the lockout ended."""
    held = SimpleNamespace(now=time.time())
    monkeypatch.setattr('pokesim.app.auth.time', SimpleNamespace(time=lambda: held.now))
    return held


def test_every_library_route_declares_an_action(library):
    declared = set(policy.ROUTE_ACTIONS)
    served = {(method, route.path) for route in library.app.routes if isinstance(route, APIRoute)
              for method in route.methods}
    assert served - declared == set()
    assert declared - served == set()


def test_game_actions_deny_what_they_do_not_know():
    assert policy.game_action('GET', 'api/state') == 'adventure.watch'
    assert policy.game_action('GET', 'api/states') == 'adventure.manage'
    assert policy.game_action('POST', 'api/control', 'press') == 'adventure.play'
    assert policy.game_action('POST', 'api/control', 'format_disk') is None
    assert policy.game_action('POST', 'api/control', None) is None
    assert policy.game_action('POST', 'internal/shutdown') is None
    assert policy.game_action('DELETE', 'api/state') is None


# Game reads whose query flags change what they return.
READS_WITH_FLAGS = {'api/state': ('storage', 'view'), 'api/pokedex': ('version', 'view'),
                    'api/events': ('limit', 'all', 'types', 'before'), 'api/shiny-log': ('before',),
                    'api/audio': ('after',), 'feed.xml': ('types', 'all', 'limit', 'min_priority')}


def test_a_query_flag_never_changes_who_may_read_the_game(library, people):
    library.manager.auth.grant(people.blue, people.alice['id'], 'viewer', people.bob['id'])
    viewer, stranger = library.login('alice'), library.browser()
    for path, flags in READS_WITH_FLAGS.items():
        assert policy.game_action('GET', path) == 'adventure.watch'
        for query in ('', *(f'?{flag}=1' for flag in flags)):
            assert viewer.get(f'/games/{people.blue}/{path}{query}').status_code == 200, (path, query)
            assert stranger.get(f'/games/{people.blue}/{path}{query}').status_code == 401, (path, query)


def test_play_settings_and_the_next_activity_need_their_roles():
    assert policy.ROUTE_ACTIONS[('PATCH', '/api/v1/adventures/{aid}/play')] == 'adventure.manage'
    assert policy.game_action('POST', 'api/control', 'pin_goal') == 'adventure.manage'
    assert policy.game_action('POST', 'api/control', 'unpin_goal') == 'adventure.manage'
    assert policy.game_action('GET', 'api/goals') == 'adventure.watch'


def test_a_fresh_library_asks_for_setup_and_needs_the_logged_code(library):
    client = library.client
    assert client.get('/', follow_redirects=False).headers['location'] == '/setup'
    refused = client.get('/api/v1/adventures')
    assert refused.status_code == 401 and refused.json()['code'] == 'setup_required'
    wrong = client.post('/api/v1/auth/setup', json={'username': 'admin', 'password': PASSWORD, 'code': 'nope'})
    assert wrong.status_code == 401
    code = library.manager.setup_code.issue()
    made = client.post('/api/v1/auth/setup', json={'username': 'admin', 'password': PASSWORD, 'code': code})
    assert made.status_code == 200 and made.json()['role'] == 'admin'
    client.headers['X-PokeSim-CSRF'] = made.json()['csrf_token']
    assert client.get('/api/v1/adventures').status_code == 200
    again = library.browser().post('/api/v1/auth/setup', json={'username': 'second', 'password': PASSWORD, 'code': code})
    assert again.status_code == 409


def test_setup_gives_older_adventures_to_the_first_admin(library):
    older = library.manager.registry.create('Before accounts', 'fixture', {}, identifier())
    code = library.manager.setup_code.issue()
    made = library.client.post('/api/v1/auth/setup', json={'username': 'admin', 'password': PASSWORD, 'code': code})
    assert library.manager.registry.adventure(older['id'])['owner_id'] == made.json()['user']['id']


def test_a_password_check_that_cannot_run_is_never_a_wrong_password(library, people, monkeypatch):
    """The overnight suite once refused alice's right password: under load Argon2 could not get its
    64 MiB and raised a bare VerificationError, which read as a mismatch. It is tried again, and a check
    that keeps failing answers 503 without counting as a failed guess."""
    from argon2.exceptions import VerificationError
    auth = library.manager.auth
    failures = []

    class Busy:
        def __init__(self, real):
            self.real = real

        def __getattr__(self, name):
            return getattr(self.real, name)

        def verify(self, stored, password):
            if failures:
                failures.pop()
                raise VerificationError('Memory allocation error')
            return self.real.verify(stored, password)

    monkeypatch.setattr(auth, 'hasher', Busy(auth.hasher))
    monkeypatch.setattr('pokesim.app.auth.time.sleep', lambda seconds: None)
    failures[:] = [1, 1]
    assert library.login('alice').get('/api/v1/adventures').status_code == 200
    failures[:] = [1, 1, 1]
    client = library.browser()
    refused = client.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD})
    assert refused.status_code == 503, refused.text
    failures[:] = [1, 1, 1]
    assert client.post('/api/v1/auth/login', json={'username': 'nobody', 'password': PASSWORD}).status_code == 503
    assert client.post('/api/v1/auth/login', json={'username': 'alice', 'password': 'wrong'}).status_code == 401
    assert library.login('alice')


def test_only_a_few_password_checks_run_at_once(library, people, monkeypatch):
    """Each check takes 64 MiB, so a burst of logins waits its turn and one that waits too long is told
    the server is busy, never that its password was wrong."""
    from pokesim.app import auth as module
    auth = library.manager.auth
    monkeypatch.setattr(module, 'CHECK_WAIT', 0.05)
    held = [auth.checks.acquire(timeout=1) for _ in range(module.CHECKS_AT_ONCE)]
    assert all(held) and not auth.checks.acquire(timeout=0)
    client = library.browser()
    busy = client.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD})
    assert busy.status_code == 503, busy.text
    auth.checks.release()
    assert client.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 200
    for _ in held[1:]:
        auth.checks.release()


@pytest.mark.parametrize('library', [FULL_COST_HASH], indirect=True)
def test_a_password_is_stored_at_the_default_hash_cost_and_logs_in(library):
    alice = library.user('alice')
    auth = library.manager.auth
    stored = auth.db.execute('SELECT password_hash FROM users WHERE id=?', (alice['id'],)).fetchone()[0]
    cost = extract_parameters(stored)
    assert (cost.time_cost, cost.memory_cost, cost.parallelism) == (
        DEFAULT_TIME_COST, DEFAULT_MEMORY_COST, DEFAULT_PARALLELISM)
    library.login('alice')
    refused = library.browser().post('/api/v1/auth/login', json={'username': 'alice', 'password': 'wrong password'})
    assert refused.status_code == 401


def test_login_refuses_wrong_passwords_and_then_slows_down(library, people, clock):
    client = library.browser()
    for _ in range(5):
        assert client.post('/api/v1/auth/login', json={'username': 'alice', 'password': 'wrong password'}).status_code == 401
    limited = client.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD})
    assert limited.status_code == 429 and 'Retry-After' in limited.headers


def browser_at(library, host, **headers):
    """A browser that connects from `host`, sending `headers` on every request."""
    client = TestClient(library.app, client=(host, 50000), headers=headers)
    client.headers['X-PokeSim-CSRF'] = client.get('/api/v1/session').json()['csrf_token']
    return client


def test_a_trusted_proxy_names_the_client_and_nobody_else_can():
    networks = proxy_networks('198.51.100.5, 198.51.100.64/26')
    assert forwarded_client('198.51.100.5', '203.0.113.9', networks) == '203.0.113.9'
    assert forwarded_client('198.51.100.6', '203.0.113.9', networks) == '198.51.100.6'
    # A client writes what it likes at the left. Only the hop the proxy added counts.
    assert forwarded_client('198.51.100.5', '203.0.113.66, 203.0.113.9', networks) == '203.0.113.9'
    assert forwarded_client('198.51.100.5', '203.0.113.9, 198.51.100.70', networks) == '203.0.113.9'
    assert forwarded_client('198.51.100.5', 'not an address', networks) == '198.51.100.5'
    assert forwarded_client('198.51.100.5', '', networks) == '198.51.100.5'
    # Hops with a port or brackets, and a proxy seen through a dual stack socket, still count.
    assert forwarded_client('198.51.100.5', '203.0.113.9:4711', networks) == '203.0.113.9'
    assert forwarded_client('198.51.100.5', '[2001:db8::9]:443', networks) == '2001:db8::9'
    assert forwarded_client('198.51.100.5', '[2001:db8::9]', networks) == '2001:db8::9'
    assert forwarded_client('::ffff:198.51.100.5', '203.0.113.9', networks) == '203.0.113.9'
    assert forwarded_client('198.51.100.5', '203.0.113.9, ::ffff:198.51.100.70', networks) == '203.0.113.9'
    assert forwarded_client('::ffff:198.51.100.6', '203.0.113.9', networks) == '198.51.100.6'
    with pytest.raises(ValueError, match='every address'):
        proxy_networks('0.0.0.0/0')


def test_a_client_from_the_default_gateway_cannot_pick_its_address(library, people, clock):
    """Docker NATs direct clients to the gateway, which a wide trusted network may contain."""
    import ipaddress
    library.manager.trusted_proxies = proxy_networks('198.51.100.0/24')
    library.manager.gateways = {ipaddress.ip_address('198.51.100.1')}
    for number in range(5):
        # Each guess claims a new address, but all of them count against the gateway.
        guesser = browser_at(library, '198.51.100.1', **{'X-Forwarded-For': f'203.0.113.{number + 1}'})
        guesser.post('/api/v1/auth/login', json={'username': 'bob', 'password': 'wrong password'})
    fresh = browser_at(library, '198.51.100.1', **{'X-Forwarded-For': '203.0.113.99'})
    assert fresh.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 429
    # The proxy itself, elsewhere in the network, still names its clients.
    proxied = browser_at(library, '198.51.100.5', **{'X-Forwarded-For': '203.0.113.50'})
    assert proxied.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 200
    assert library.manager.auth.sessions(people.alice['id'])[0]['ip'] == '203.0.113.50'


def test_failed_logins_behind_the_proxy_lock_out_only_the_client_that_made_them(library, people, clock):
    library.manager.trusted_proxies = proxy_networks('198.51.100.5')
    guesser = browser_at(library, '198.51.100.5', **{'X-Forwarded-For': '203.0.113.9'})
    for _ in range(5):
        assert guesser.post('/api/v1/auth/login', json={'username': 'bob', 'password': 'wrong password'}).status_code == 401
    assert guesser.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 429
    neighbour = browser_at(library, '198.51.100.5', **{'X-Forwarded-For': '203.0.113.10'})
    assert neighbour.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 200
    assert library.manager.auth.sessions(people.alice['id'])[0]['ip'] == '203.0.113.10'
    # Sessions list the one seen last first, so the next login comes a second later.
    clock.now += 1
    # A peer that is not the proxy cannot pick its own address.
    spoofer = browser_at(library, '198.51.100.6', **{'X-Forwarded-For': '203.0.113.11'})
    assert spoofer.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 200
    assert library.manager.auth.sessions(people.alice['id'])[0]['ip'] == '198.51.100.6'


def test_guesses_from_everywhere_slow_an_account_by_a_minute_at_most(library, people, clock):
    # Held still, since two dozen password checks on a slow runner can outlast the minute.
    own = browser_at(library, '198.51.100.20')
    first = own.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD})
    assert first.status_code == 200
    own.headers['X-PokeSim-CSRF'] = first.json()['csrf_token']
    for number in range(12):
        stranger = browser_at(library, f'203.0.113.{number + 1}')
        assert stranger.post('/api/v1/auth/login', json={'username': 'alice', 'password': 'wrong'}).status_code in {401, 429}
    waiting = browser_at(library, '203.0.113.100').post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD})
    assert waiting.status_code == 429 and int(waiting.headers['Retry-After']) <= USER_LOCKOUT + 1
    # Another browser at the address Alice has a session from still waits, as does one with a
    # forged cookie.
    for cookie in (None, own.cookies.get('pokesim_known') + 'x'):
        other = browser_at(library, '198.51.100.20')
        if cookie:
            other.cookies.set('pokesim_known', cookie, path='/api/v1/auth/login')
        assert other.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 429
    # The browser Alice logged in from before is not made to wait.
    assert own.post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 200
    # Her cookie does not let a browser past the wait on another account.
    for number in range(12):
        browser_at(library, f'203.0.113.{number + 1}').post(
            '/api/v1/auth/login', json={'username': 'bob', 'password': 'wrong'})
    copied = browser_at(library, '198.51.100.20')
    copied.cookies.set('pokesim_known', own.cookies.get('pokesim_known'), path='/api/v1/auth/login')
    assert copied.post('/api/v1/auth/login', json={'username': 'bob', 'password': PASSWORD}).status_code == 429


def test_a_known_browser_stops_counting_when_sessions_end_or_time_runs_out(library, people, monkeypatch):
    from types import SimpleNamespace
    from pokesim.app import auth as auth_module
    auth, uid = library.manager.auth, people.alice['id']
    now = [1_000_000_000.0]
    monkeypatch.setattr(auth_module, 'time', SimpleNamespace(time=lambda: now[0]))
    cookie = auth.known_browser(uid)
    assert auth.browser_knows(cookie, uid)
    now[0] += auth_module.KNOWN_SECONDS + 1
    assert not auth.browser_knows(cookie, uid)
    # A new password, an admin ending her sessions, or every session ending at once forgets it too.
    for forget in (lambda: auth.set_password(uid, 'another password 1'), lambda: auth.end_sessions(uid),
                   auth.end_all_sessions):
        cookie = auth.known_browser(uid)
        assert auth.browser_knows(cookie, uid)
        forget()
        assert not auth.browser_knows(cookie, uid)


def test_stylesheets_and_health_checks_skip_the_account_lookups(library, people, monkeypatch):
    looked_up = []
    original = library.manager.actor
    monkeypatch.setattr(library.manager, 'actor', lambda request: looked_up.append(request.url.path) or original(request))
    client = library.login('alice')
    looked_up.clear()
    assert client.get('/health/live').status_code == 200
    assert client.get('/static/app.js').status_code == 200
    assert looked_up == []
    assert client.get('/api/v1/adventures').status_code == 200
    assert looked_up == ['/api/v1/adventures']


def test_a_quiet_key_forgets_its_failures(monkeypatch):
    clock = SimpleNamespace(time=lambda: 1000.0)
    monkeypatch.setattr('pokesim.app.auth.time', clock)
    limiter = Limiter()
    for _ in range(20):
        limiter.fail('user:alice', longest=60)
    assert 0 < limiter.wait('user:alice') <= 61
    for _ in range(20):
        limiter.fail('ip:203.0.113.1')
    assert limiter.wait('ip:203.0.113.1') > 61
    clock.time = lambda: 1000.0 + Limiter.LONGEST * 3
    limiter.fail('ip:203.0.113.1')
    assert limiter.kinds['ip']['ip:203.0.113.1'][0] == 1 and limiter.wait('ip:203.0.113.1') == 0


def test_a_flood_of_new_keys_keeps_the_counts_that_matter(clock):
    limiter = Limiter()
    for _ in range(Limiter.FREE - 1):
        limiter.fail('user:alice')
    # One guess each from thousands of made-up addresses, three keys per guess, fills the table.
    for number in range(Limiter.KEEP // 2):
        limiter.fail(f'ip:198.51.{number}', f'pair:198.51.{number} bob', f'user:nobody{number}')
    # Alice's count still stands, so the next guess locks her account.
    limiter.fail('user:alice', longest=60)
    assert limiter.wait('user:alice') > 0
    assert len(limiter.kinds['ip']) <= Limiter.KEEP


def test_the_oldest_key_of_a_kind_goes_first(monkeypatch):
    monkeypatch.setattr(Limiter, 'KEEP', 3)
    limiter = Limiter()
    for key in ('ip:a', 'ip:b', 'ip:c', 'ip:a', 'ip:d'):
        limiter.fail(key)
    assert list(limiter.kinds['ip']) == ['ip:c', 'ip:a', 'ip:d']


def test_logout_ends_the_session(library, people):
    alice = library.login('alice')
    assert alice.get('/api/v1/adventures').status_code == 200
    assert alice.post('/api/v1/auth/logout').status_code == 200
    assert alice.get('/api/v1/adventures').status_code == 401


def test_members_see_only_their_own_and_granted_adventures(library, people):
    alice = library.login('alice')
    shown = {row['id']: row['access'] for row in alice.get('/api/v1/adventures').json()['adventures']}
    assert shown == {people.red: 'owner'}
    assert alice.get(f'/api/v1/adventures/{people.blue}').status_code == 404
    assert alice.post(f'/api/v1/adventures/{people.blue}/stop', json={}).status_code == 404
    library.manager.auth.grant(people.blue, people.alice['id'], 'viewer', people.bob['id'])
    shown = {row['id']: row['access'] for row in alice.get('/api/v1/adventures').json()['adventures']}
    assert shown == {people.red: 'owner', people.blue: 'viewer'}
    assert alice.post(f'/api/v1/adventures/{people.blue}/stop', json={}).status_code == 403
    admin = library.login('admin')
    assert {row['id'] for row in admin.get('/api/v1/adventures').json()['adventures']} == {people.red, people.blue}


def test_a_member_gets_no_comparison_row_or_figures_for_an_adventure_they_cannot_watch(library, people):
    # The Statistics comparison is this same list, so an adventure left out has no row and no figures.
    library.manager.registry.update(people.red, summary={'collection': {'registered': 12, 'dex_total': 151, 'as_of': 3600}})
    # Long enough that no random id holds one. An id once began with 4321, which stood here.
    figures = {'registered': 987650000001, 'shinies_held': 987650000002, 'league_wins': 987650000003,
               'level100_species': 987650000004}
    library.manager.registry.update(people.blue, summary={'collection': {**figures, 'dex_total': 151, 'as_of': 7200}})
    alice = library.login('alice')
    listing = alice.get('/api/v1/adventures')
    assert [row['id'] for row in listing.json()['adventures']] == [people.red]
    assert listing.json()['adventures'][0]['summary']['collection']['registered'] == 12
    for leaked in (people.blue, 'Blue', *map(str, figures.values())):
        assert leaked not in listing.text
    # A share brings the row and its figures in, and nothing else.
    library.manager.auth.grant(people.blue, people.alice['id'], 'viewer', people.bob['id'])
    rows = {row['id']: row['summary']['collection'] for row in alice.get('/api/v1/adventures').json()['adventures']}
    assert rows[people.blue]['registered'] == figures['registered']


def test_a_member_hears_only_about_problems_with_adventures_they_can_watch(library, people):
    from pokesim.app.watchdog import Problem
    with library.manager.watchdog.guard:
        for key, aid in (('red', people.red), ('blue', people.blue), ('library', None)):
            library.manager.watchdog.problems[key] = Problem(key, 'stall', f'{key} is stuck in a secret place', 1.0, aid)

    def heard(client):
        return {problem['adventure_id'] for problem in client.get('/api/v1/watchdog').json()['problems']}
    alice = library.login('alice')
    assert heard(alice) == {people.red}
    library.manager.auth.grant(people.blue, people.alice['id'], 'viewer', people.bob['id'])
    assert heard(alice) == {people.red, people.blue}
    # The library list says the same, and library problems are for admins.
    assert {problem['adventure_id'] for problem in alice.get('/api/v1/adventures').json()['attention']['problems']} \
        == {people.red, people.blue}
    assert heard(library.login('admin')) == {people.red, people.blue, None}


def test_a_manager_changes_the_speed_and_the_running_game_gets_it(library, people):
    sent = []

    def request(method, path, body=None, **kwargs):
        sent.append((method, path, body))
        return dict(body)
    with library.manager.supervisor.guard:
        library.manager.supervisor.children[people.blue] = SimpleNamespace(request=request)
    library.manager.auth.grant(people.blue, people.alice['id'], 'manager', people.bob['id'])
    library.manager.auth.grant(people.blue, library.user('carol')['id'], 'player', people.bob['id'])
    manager, player = library.login('alice'), library.login('carol')

    changed = manager.patch(f'/api/v1/adventures/{people.blue}/speed', json={'speed': 4})
    assert changed.status_code == 200, changed.text
    assert library.manager.registry.adventure(people.blue)['settings']['speed'] == 4
    assert sent == [('POST', '/internal/speed', {'speed': 4})]
    # The rest of the settings stay the owner's, and a player cannot change the speed.
    assert manager.patch(f'/api/v1/adventures/{people.blue}', json={'settings': {'speed': 2}}).status_code == 403
    assert player.patch(f'/api/v1/adventures/{people.blue}/speed', json={'speed': 2}).status_code == 403
    assert manager.patch(f'/api/v1/adventures/{people.blue}/speed', json={'speed': 2, 'seed': 1}).status_code == 409
    assert library.manager.registry.adventure(people.blue)['settings']['speed'] == 4


def test_watchers_read_the_game_but_only_whoever_holds_control_presses_buttons(library, people):
    library.manager.auth.grant(people.blue, people.alice['id'], 'viewer', people.bob['id'])
    alice, bob = library.login('alice'), library.login('bob')
    assert alice.get(f'/games/{people.blue}/api/state').status_code == 200
    assert alice.post(f'/games/{people.blue}/api/control', json={'action': 'press', 'button': 'a'}).status_code == 403
    assert alice.get(f'/games/{people.blue}/api/states').status_code == 403
    assert bob.post(f'/games/{people.blue}/api/control', json={'action': 'press', 'button': 'a'}).status_code == 409
    assert bob.post(f'/games/{people.blue}/api/lease', json={'action': 'request'}).json()['you_hold']
    assert bob.post(f'/games/{people.blue}/api/control', json={'action': 'press', 'button': 'a'}).status_code == 200
    assert bob.post(f'/games/{people.blue}/api/control', json={'action': 'unknown'}).status_code == 404
    assert alice.get(f'/games/{people.red}/api/state').status_code == 200
    stranger = library.browser()
    assert stranger.get(f'/games/{people.red}/api/state').status_code == 401
    page = stranger.get(f'/games/{people.red}/', follow_redirects=False)
    assert page.status_code in {303, 307} and page.headers['location'].startswith('/login?next=')


def test_a_role_lost_while_the_game_request_streams_counts(library, people, meanwhile):
    auth, bob = library.manager.auth, library.login('bob')
    auth.grant(people.red, people.bob['id'], 'manager', people.alice['id'])
    meanwhile(lambda: auth.grant(people.red, people.bob['id'], 'player', people.alice['id']))
    paused = bob.post(f'/games/{people.red}/api/control', json={'action': 'pause'})
    assert paused.status_code == 403, paused.text
    meanwhile(lambda: auth.grant(people.red, people.bob['id'], 'viewer', people.alice['id']))
    asked = bob.post(f'/games/{people.red}/api/lease', json={'action': 'request'})
    assert asked.status_code == 403, asked.text
    assert not library.manager.leases.holds(people.red, library.manager.actor_for(people.bob))


def test_admin_only_routes_refuse_members(library, people):
    alice = library.login('alice')
    for method, path in [('GET', '/api/v1/users'), ('GET', '/api/v1/backups'), ('POST', '/api/v1/backups'),
                         ('GET', '/api/v1/notifications'), ('POST', '/api/v1/invites'), ('PATCH', '/api/v1/settings')]:
        assert alice.request(method, path, json={}).status_code == 403, path
    private = {'data_dir', 'app_revision', 'pages_revision'}
    assert not private & set(alice.get('/api/v1/settings').json())
    assert private <= set(library.login('admin').get('/api/v1/settings').json())


def test_a_new_adventure_belongs_to_whoever_made_it(library, people, monkeypatch):
    library.manager.auth.update_user(people.bob['id'], can_create=False)
    bob = library.login('bob')
    refused = bob.post('/api/v1/adventures', json={'name': 'Nope', 'rom_id': 'fixture', 'request_id': identifier()})
    assert refused.status_code == 403
    alice = library.login('alice')
    made = alice.post('/api/v1/adventures', json={'name': 'Mine', 'rom_id': 'fixture', 'request_id': identifier()})
    assert made.status_code == 200, made.text
    assert library.manager.registry.adventure(made.json()['id'])['owner_id'] == people.alice['id']


def test_an_invite_makes_one_member(library, people):
    admin = library.login('admin')
    url = admin.post('/api/v1/invites', json={}).json()['url']
    token = url.rsplit('/', 1)[1]
    guest = library.browser()
    assert guest.get(f'/invite/{token}').status_code == 200
    joined = guest.post('/api/v1/auth/invite', json={'token': token, 'username': 'carol', 'password': PASSWORD})
    assert joined.status_code == 200 and joined.json()['role'] == 'member'
    again = library.browser().post('/api/v1/auth/invite', json={'token': token, 'username': 'dave', 'password': PASSWORD})
    assert again.status_code == 409
    assert library.browser().get(f'/invite/{token}').status_code == 404


@pytest.mark.parametrize('lost_to', ['another accept', 'a revoke', 'expiry'])
def test_an_invite_lost_while_the_password_hashes_makes_no_account(library, people, monkeypatch, lost_to):
    from pokesim.app.errors import Conflict
    auth = library.manager.auth
    raw, invite = auth.create_invite(people.admin['id'])
    real, raced = auth.hasher, []

    class Hasher:
        """The real hasher, except the first hash lets the invite go to ``lost_to`` meanwhile."""
        def __getattr__(self, name):
            return getattr(real, name)

        def hash(self, password):
            if not raced:
                raced.append(lost_to)
                if lost_to == 'another accept':
                    auth.accept_invite(raw, 'dave', PASSWORD)
                elif lost_to == 'a revoke':
                    auth.revoke_invite(invite['id'])
                else:
                    with auth.lock, auth.db:
                        auth.db.execute('UPDATE invites SET expires=? WHERE id=?', (time.time() - 1, invite['id']))
            return real.hash(password)

    monkeypatch.setattr(auth, 'hasher', Hasher())
    with pytest.raises(Conflict):
        auth.accept_invite(raw, 'carol', PASSWORD)
    assert raced and auth.user_by_name('carol') is None
    assert (auth.user_by_name('dave') is not None) == (lost_to == 'another accept')


def test_a_taken_username_leaves_the_invite_unused(library, people):
    from pokesim.app.errors import Conflict
    auth = library.manager.auth
    raw, _ = auth.create_invite(people.admin['id'])
    with pytest.raises(Conflict, match='taken'):
        auth.accept_invite(raw, 'alice', PASSWORD)
    assert auth.invite(raw) is not None


def test_a_share_link_opens_one_adventure_view_only(library, people):
    alice = library.login('alice')
    url = alice.post(f'/api/v1/adventures/{people.red}/shares', json={}).json()['url']
    visitor = library.browser()
    opened = visitor.get(urlsplit(url).path, follow_redirects=False)
    assert opened.status_code == 303 and opened.headers['location'] == f'/view/{people.red}/'
    assert visitor.get(f'/view/{people.red}/api/state').status_code == 200
    assert visitor.get(f'/games/{people.red}/api/state').status_code == 401
    assert visitor.get(f'/view/{people.blue}/api/state').status_code in {401, 404}
    assert visitor.get('/api/v1/adventures').status_code == 401
    share_id = alice.get(f'/api/v1/adventures/{people.red}/sharing').json()['shares'][0]['id']
    alice.delete(f'/api/v1/adventures/{people.red}/shares/{share_id}')
    assert visitor.get(f'/view/{people.red}/api/state').status_code == 401
    # A turned-off link sends a browser opening the page to the login, not to a JSON error.
    page = visitor.get(f'/view/{people.red}/', follow_redirects=False)
    assert page.status_code == 303 and page.headers['location'].startswith('/login?')


def test_only_the_owner_manages_sharing(library, people):
    alice, bob = library.login('alice'), library.login('bob')
    assert bob.get(f'/api/v1/adventures/{people.red}/sharing').status_code == 404
    granted = alice.post(f'/api/v1/adventures/{people.red}/grants', json={'user_id': people.bob['id'], 'role': 'viewer'})
    assert granted.status_code == 200
    assert bob.get(f'/api/v1/adventures/{people.red}/sharing').status_code == 403
    playing = alice.post(f'/api/v1/adventures/{people.red}/grants', json={'user_id': people.bob['id'], 'role': 'player'})
    assert playing.status_code == 200
    assert bob.get(f'/api/v1/adventures/{people.red}/sharing').status_code == 403
    owning = alice.post(f'/api/v1/adventures/{people.red}/grants', json={'user_id': people.bob['id'], 'role': 'owner'})
    assert owning.status_code in {409, 422}


def test_sharing_needs_a_real_person(library, people):
    alice = library.login('alice')
    for user_id in ({}, ['x'], 42, 'f' * 32):
        refused = alice.post(f'/api/v1/adventures/{people.red}/grants', json={'user_id': user_id, 'role': 'viewer'})
        assert refused.status_code == 409 and refused.json()['detail'] == 'Choose a person to share with', user_id
    library.manager.auth.update_user(people.bob['id'], disabled=True)
    refused = alice.post(f'/api/v1/adventures/{people.red}/grants', json={'user_id': people.bob['id'], 'role': 'viewer'})
    assert refused.status_code == 409
    assert library.manager.auth.grants_for(people.bob['id']) == {}


def test_trades_stay_between_one_owners_adventures(library, people):
    alice = library.login('alice')
    refused = alice.post('/api/v1/interactions/trades', json={'left_id': people.red, 'right_id': people.blue})
    assert refused.status_code == 404
    library.manager.auth.grant(people.blue, people.alice['id'], 'viewer', people.bob['id'])
    refused = alice.post('/api/v1/interactions/trades', json={'left_id': people.red, 'right_id': people.blue})
    assert refused.status_code == 403
    assert alice.get(f'/api/v1/interactions/trade-builder/pokemon?adventure_id={people.blue}').status_code == 403
    status = alice.get('/api/v1/interactions').json()
    assert status['participants'] == [people.red] and status['attention'] is None


def test_the_api_reference_is_for_admins_only(library, people):
    stranger, alice, admin = library.browser(), library.login('alice'), library.login('admin')
    for path in ('/docs', '/openapi.json'):
        assert stranger.get(path).status_code == 404, path
        assert alice.get(path).status_code == 404, path
        assert admin.get(path).status_code == 200, path
    schema = admin.get('/openapi.json').json()
    assert '/api/v1/adventures' in schema['paths'] and '/docs' not in schema['paths']
    page = admin.get('/docs').text
    assert '/api/v1/users/{uid}' in page and 'library.users' in page and '<script' not in page


def test_without_accounts_the_api_reference_stays_off_unless_turned_on(tmp_path, monkeypatch):
    monkeypatch.delenv('API_DOCS', raising=False)
    manager = Manager(tmp_path, 'http://testserver', auth='none')
    monkeypatch.setattr(manager, 'start', lambda: None)
    client = TestClient(create_app(manager))
    assert client.get('/docs').status_code == 404 and client.get('/openapi.json').status_code == 404
    monkeypatch.setenv('API_DOCS', '1')
    assert client.get('/docs').status_code == 200 and client.get('/openapi.json').status_code == 200
    manager.close()


def test_loopback_names_only_this_machine():
    from pokesim.app.manager import loopback
    assert all(map(loopback, ('127.0.0.1', '127.0.0.2', '::1', 'localhost')))
    assert not any(map(loopback, ('0.0.0.0', '::', '192.0.2.10', 'pokesim.example.com', '')))


def test_an_open_library_on_the_network_warns_once_until_dismissed(tmp_path, monkeypatch):
    manager = Manager(tmp_path, 'http://testserver', auth='none')
    monkeypatch.setattr(manager, 'start', lambda: None)
    client = TestClient(create_app(manager))
    # The desktop app and a server on 127.0.0.1 serve one machine, so they say nothing.
    assert client.get('/api/v1/session').json()['setup_recommended'] is False
    manager.listen_host = '0.0.0.0'
    session = client.get('/api/v1/session').json()
    assert session['setup_recommended'] is True
    client.headers['X-PokeSim-CSRF'] = session['csrf_token']
    assert client.post('/api/v1/open-notice/dismiss', json={}).json() == {'setup_recommended': False}
    assert client.get('/api/v1/session').json()['setup_recommended'] is False
    manager.close()
    # The Library keeps the dismissal, so a restart does not bring the notice back.
    again = Manager(tmp_path, 'http://testserver', auth='none')
    again.listen_host = '0.0.0.0'
    assert not again.open_notice()
    again.close()


def test_a_library_with_accounts_never_shows_the_open_notice(library, people):
    library.manager.listen_host = '0.0.0.0'
    assert not library.login('admin').get('/api/v1/session').json().get('setup_recommended')
    assert library.login('alice').post('/api/v1/open-notice/dismiss', json={}).status_code == 403


def older_library(root):
    """A Library as 0.6.x left it: tables on schema 1."""
    import sqlite3
    Manager(root).close()
    db = sqlite3.connect(root / 'app.sqlite')
    with db:
        db.execute('PRAGMA user_version=1')
    db.close()


def test_without_auth_a_library_stays_open_until_it_uses_accounts(tmp_path, monkeypatch):
    for name in ('AUTH', 'POKESIM_ADMIN_USER', 'POKESIM_ADMIN_PASSWORD', 'OIDC_ISSUER', 'AUTH_PROXY_HEADER'):
        monkeypatch.delenv(name, raising=False)
    older = tmp_path / 'older'
    older_library(older)
    reopened = Manager(older, auth='auto')
    assert reopened.auth_mode == 'none'
    reopened.close()
    fresh = Manager(tmp_path / 'fresh', auth='auto')
    assert fresh.auth_mode == 'none' and not fresh.needs_setup
    # A login set up in the environment asks for accounts.
    for name, value in (('OIDC_ISSUER', 'https://id.example.com'), ('AUTH_PROXY_HEADER', 'Remote-User')):
        monkeypatch.setenv(name, value)
        assert fresh.resolve_auth('auto') == 'accounts', name
        monkeypatch.delenv(name)
    fresh.close()
    monkeypatch.setenv('AUTH', 'accounts')
    asked = Manager(older, auth='auto')
    assert asked.auth_mode == 'accounts' and asked.needs_setup
    asked.close()
    # A Library that had accounts keeps them once AUTH is unset again, even before its first admin.
    monkeypatch.delenv('AUTH')
    again = Manager(older, auth='auto')
    assert again.auth_mode == 'accounts' and again.needs_setup
    assert again.bootstrap_admin('owner', PASSWORD)['role'] == 'admin'
    again.close()
    later = Manager(older, auth='auto')
    assert later.auth_mode == 'accounts' and not later.needs_setup
    later.close()


def test_an_upgrade_with_an_admin_in_the_environment_logs_in(tmp_path, monkeypatch):
    """.env.example sets both, and the Library stayed open while the admin was never made."""
    monkeypatch.delenv('AUTH', raising=False)
    older_library(tmp_path)
    monkeypatch.setenv('POKESIM_ADMIN_USER', 'owner')
    monkeypatch.setenv('POKESIM_ADMIN_PASSWORD', PASSWORD)
    upgraded = Manager(tmp_path, auth='auto')
    assert upgraded.auth_mode == 'accounts'
    assert upgraded.bootstrap_admin('owner', PASSWORD)['role'] == 'admin'
    upgraded.close()
    # One of the two alone creates nobody, so it does not lock the Library.
    second = tmp_path / 'second'
    older_library(second)
    monkeypatch.delenv('POKESIM_ADMIN_PASSWORD')
    half = Manager(second, auth='auto')
    assert half.auth_mode == 'none'
    half.close()


def test_a_library_that_an_import_made_first_stays_open(tmp_path, monkeypatch):
    for name in ('AUTH', 'POKESIM_ADMIN_USER', 'POKESIM_ADMIN_PASSWORD', 'OIDC_ISSUER', 'AUTH_PROXY_HEADER'):
        monkeypatch.delenv(name, raising=False)
    # `pokesim import` into an empty data directory opens the Library first, without accounts.
    with pytest.raises(ValueError, match='pokesim.sqlite'):
        run(SimpleNamespace(command='import', data_dir=tmp_path / 'library', source=tmp_path / 'missing',
                            rom=tmp_path / 'missing.gb', name='Red', stopped=True))
    assert (tmp_path / 'library' / 'app.sqlite').exists()
    server = Manager(tmp_path / 'library', auth='auto')
    assert server.auth_mode == 'none' and not server.needs_setup
    server.close()


def test_the_environment_can_create_the_first_admin(library):
    user = library.manager.bootstrap_admin('owner', PASSWORD)
    assert user['role'] == 'admin' and not library.manager.needs_setup
    assert library.manager.bootstrap_admin('another', PASSWORD) is None
    library.login('owner')


def test_reset_password_from_the_command_line(library, people):
    alice = library.login('alice')
    result = reset_password(library.manager.root, 'alice')
    # The command runs in its own process. The server notices within SESSION_CACHE_SECONDS.
    library.manager.auth.cache.clear()
    assert alice.get('/api/v1/adventures').status_code == 401
    assert library.browser().post('/api/v1/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 401
    library.login('alice', result['password'])
    with pytest.raises(ValueError):
        reset_password(library.manager.root, 'nobody')
    # The row that holds adventures for the owner of an older Library is nobody to log in as.
    with pytest.raises(ValueError, match='No user is called'):
        reset_password(library.manager.root, '#library-owner')


def test_any_password_that_is_not_empty_is_accepted(library, people):
    library.manager.auth.create_user('carol', 'a')
    carol = library.login('carol', 'a')
    assert carol.post('/api/v1/auth/password', json={'current_password': 'a', 'password': 'bc'}).status_code == 200
    assert carol.post('/api/v1/auth/password', json={'current_password': 'bc', 'password': ''}).status_code == 409
    library.login('carol', 'bc')
    with pytest.raises(ValueError, match='Choose a password'):
        library.manager.auth.create_user('dave', '')


def test_cookieless_session_requests_cannot_lock_out_new_browsers(library, people, monkeypatch):
    """About 1024 of them filled the table for a day, and every new browser got 429 and no CSRF token."""
    # A smaller table fills the same way with far fewer requests. Each flood is twice its size.
    limit = 64
    monkeypatch.setattr(manager_module, 'ANONYMOUS_SESSIONS', limit)
    flood = TestClient(library.app)
    for _ in range(2 * limit):
        flood.cookies.clear()
        assert flood.get('/api/v1/session').status_code == 200
    # Many addresses at once push out the oldest, not the newcomer.
    for number in range(2 * limit):
        library.manager.anonymous_session(None, f'10.0.{number // 250}.{number % 250}')
    assert len(library.manager.sessions) <= limit
    newest = max(library.manager.sessions.values(), key=lambda session: session['expires'])
    # Until a login it lasts an hour, not a day.
    assert newest['expires'] <= time.time() + 3600
    library.login('alice')


def test_the_cli_token_acts_as_the_first_admin(library, people):
    token = library.manager.issue_cli_token()
    if os.name != 'nt':  # Windows has no POSIX permission bits.
        assert (library.manager.root / 'cli.token').stat().st_mode & 0o077 == 0
    command = TestClient(library.app)
    assert command.get('/api/v1/users').status_code == 401
    command.headers['X-PokeSim-CLI-Token'] = token
    assert command.get('/api/v1/users').status_code == 200
    command.headers['X-PokeSim-CLI-Token'] = 'x' * len(token)
    assert command.get('/api/v1/users').status_code == 401


def test_a_command_never_reads_the_cli_token_half_written(library, people, monkeypatch):
    # The token file was created empty and then written, so a command that read it in between sent an
    # empty token and got a 401 (a macOS CI run of test_app_cli).
    path = library.manager.root / 'cli.token'
    old = library.manager.issue_cli_token()
    seen, real_open = [], os.open

    def opening(*args, **kwargs):
        descriptor = real_open(*args, **kwargs)
        if path.exists():
            seen.append(path.read_text(encoding='ascii'))
        return descriptor

    monkeypatch.setattr(os, 'open', opening)
    new = library.manager.issue_cli_token()
    monkeypatch.undo()
    assert seen and set(seen) <= {old, new}
    assert path.read_text(encoding='ascii') == new


def test_deleting_the_first_admin_makes_the_deleting_admin_the_library_owner(library, people):
    second = library.user('second', 'admin')
    assert library.manager.default_owner() == people.admin['id']
    deleting = library.login('second')
    assert deleting.request('DELETE', f'/api/v1/users/{people.admin["id"]}', json={'adventures': {}}).status_code == 200
    assert library.manager.default_owner() == second['id']
    # An adventure the command line imports now belongs to someone who can see it.
    token = library.manager.issue_cli_token()
    command = TestClient(library.app, headers={'X-PokeSim-CLI-Token': token})
    assert command.get('/api/v1/session').json()['user']['id'] == second['id']


def test_startup_rebinds_a_deleted_library_owner_and_its_adventures(library, people):
    from pokesim.app.registry import LIBRARY_OWNER
    manager = library.manager
    second = library.user('second', 'admin')
    # A Library from before this fix: the bound owner is gone and an import went to the placeholder.
    manager.auth.set_setting('library_owner', identifier())
    stranded = manager.registry.create('Imported', 'fixture', {}, identifier(), owner=LIBRARY_OWNER)
    assert manager.default_owner() == LIBRARY_OWNER
    manager.bind_library_owner()
    assert manager.default_owner() == people.admin['id'] != second['id']
    assert manager.registry.adventure(stranded['id'])['owner_id'] == people.admin['id']


@pytest.mark.parametrize('change', [{'disabled': True}, {'role': 'member'}], ids=['disabled', 'demoted'])
def test_turning_off_the_library_owner_hands_it_to_the_admin_who_did(library, people, change):
    from pokesim.app.registry import LIBRARY_OWNER
    manager = library.manager
    second = library.user('second', 'admin')
    library.user('third', 'admin')
    changed = library.login('second').patch(f'/api/v1/users/{people.admin["id"]}', json=change)
    assert changed.status_code == 200, changed.text
    assert manager.default_owner() == second['id']
    # `pokesim backup` and the other commands act as an admin who can still log in.
    token = manager.issue_cli_token()
    command = TestClient(library.app, headers={'X-PokeSim-CLI-Token': token})
    assert command.get('/api/v1/users').status_code == 200
    # Startup gives what is left on the placeholder to that admin, not to the one turned off.
    stranded = manager.registry.create('Imported', 'fixture', {}, identifier(), owner=LIBRARY_OWNER)
    manager.bind_library_owner()
    assert manager.registry.adventure(stranded['id'])['owner_id'] == second['id']


def test_startup_rebinds_a_disabled_library_owner(library, people):
    from pokesim.app.registry import LIBRARY_OWNER
    manager = library.manager
    second = library.user('second', 'admin')
    # A Library from before this fix: the bound owner was disabled and the setting kept them.
    with manager.auth.lock, manager.auth.db:
        manager.auth.db.execute('UPDATE users SET disabled=1 WHERE id=?', (people.admin['id'],))
    stranded = manager.registry.create('Imported', 'fixture', {}, identifier(), owner=LIBRARY_OWNER)
    manager.bind_library_owner()
    assert manager.default_owner() == second['id']
    assert manager.registry.adventure(stranded['id'])['owner_id'] == second['id']


def test_the_first_admin_a_proxy_names_owns_the_older_library_at_once(library):
    """Without the bind, older adventures stayed on the placeholder until the next start."""
    manager = library.manager
    older = manager.registry.create('Older', 'fixture', {}, identifier())
    assert manager.needs_setup
    carol = manager.proxy_user('carol', 'admin')
    assert manager.default_owner() == carol['id']
    assert manager.registry.adventure(older['id'])['owner_id'] == carol['id']
    # A later admin from the proxy does not take the Library over.
    dave = manager.proxy_user('dave', 'admin')
    assert manager.default_owner() == carol['id'] != dave['id']


def request_from(host, headers):
    return SimpleNamespace(client=SimpleNamespace(host=host), headers={key.lower(): value for key, value in headers.items()})


def test_proxy_headers_count_only_from_the_trusted_proxy_with_its_secret():
    proxy = ProxyAuth('Remote-User', 's' * 20, '198.51.100.5/32', groups_header='Remote-Groups', gateways=set())
    sent = {'Remote-User': 'carol', 'Remote-Groups': 'pokesim-admins', ProxyAuth.SECRET_HEADER: 's' * 20}
    assert proxy.identify(request_from('198.51.100.5', sent)) == ('carol', 'admin')
    assert proxy.identify(request_from('198.51.100.6', sent)) is None
    assert proxy.identify(request_from('198.51.100.5', {**sent, ProxyAuth.SECRET_HEADER: 'wrong'})) is None
    assert proxy.identify(request_from('198.51.100.5', {**sent, 'Remote-Groups': 'friends'})) == ('carol', 'member')
    with pytest.raises(ValueError, match='every address'):
        ProxyAuth('Remote-User', 's' * 20, '0.0.0.0/0', gateways=set())
    with pytest.raises(ValueError, match='default gateway'):
        ProxyAuth('Remote-User', 's' * 20, '198.51.100.0/24', gateways={ipaddress.ip_address('198.51.100.1')})
    with pytest.raises(ValueError, match='16 characters'):
        ProxyAuth('Remote-User', 'short', '198.51.100.5/32', gateways=set())


def test_a_proxy_user_the_proxy_stops_naming_is_signed_out_despite_the_cookie(library):
    """The session cookie a proxy login gets only holds its CSRF token. It used to sign the user in
    on its own, so an admin the proxy dropped from every group stayed an admin for 14 days."""
    manager = library.manager
    manager.proxy = ProxyAuth('Remote-User', 's' * 20, '198.51.100.5/32', groups_header='Remote-Groups',
                              default_role='', member_group='pokesim', gateways=set())
    sent = {'Remote-User': 'carol', 'Remote-Groups': 'pokesim-admins', ProxyAuth.SECRET_HEADER: 's' * 20}
    browser = TestClient(library.app, client=('198.51.100.5', 50000), headers=sent)
    assert browser.get('/api/v1/session').json()['role'] == 'admin'
    assert browser.cookies.get(manager_module.SESSION_COOKIE)
    assert browser.get('/api/v1/users').status_code == 200
    browser.headers['Remote-Groups'] = 'friends'
    assert browser.get('/api/v1/session').json()['authenticated'] is False
    assert browser.get('/api/v1/users').status_code in {401, 403}
    del browser.headers['Remote-User']
    assert browser.get('/api/v1/users').status_code in {401, 403}


class Provider:
    """A tiny OpenID provider: discovery, keys, and a token endpoint that signs what it is told."""

    issuer = 'https://id.example'

    def __init__(self):
        from joserfc.jwk import RSAKey
        self.key = RSAKey.generate_key(2048, parameters={'kid': 'one', 'use': 'sig'})
        self.claims = {}

    def handle(self, request):
        from joserfc import jwt
        if request.url.path == '/.well-known/openid-configuration':
            return httpx.Response(200, json={'issuer': self.issuer, 'jwks_uri': self.issuer + '/keys',
                                             'authorization_endpoint': self.issuer + '/authorize',
                                             'token_endpoint': self.issuer + '/token',
                                             'id_token_signing_alg_values_supported': ['RS256']})
        if request.url.path == '/keys':
            return httpx.Response(200, json={'keys': [self.key.as_dict(private=False)]})
        if request.url.path == '/token':
            token = jwt.encode({'alg': 'RS256', 'kid': 'one'}, self.claims, self.key)
            return httpx.Response(200, json={'id_token': token})
        return httpx.Response(404)


def test_oidc_logs_in_with_a_checked_id_token(library, people):
    import time
    provider = Provider()
    library.manager.oidc = OIDC(provider.issuer, 'pokesim', 'secret', 'http://testserver/auth/oidc/callback',
                                transport=httpx.MockTransport(provider.handle))
    browser = library.browser()
    start = browser.get('/auth/oidc/login', follow_redirects=False)
    assert start.status_code == 303
    query = parse_qs(urlsplit(start.headers['location']).query)
    assert query['code_challenge_method'] == ['S256']
    state, nonce = query['state'][0], query['nonce'][0]
    now = int(time.time())
    provider.claims = {'iss': provider.issuer, 'sub': 'u-1', 'aud': 'pokesim', 'exp': now + 300, 'iat': now,
                       'nonce': nonce, 'preferred_username': 'erin', 'groups': ['pokesim']}
    done = browser.get(f'/auth/oidc/callback?state={state}&code=abc', follow_redirects=False)
    assert done.status_code == 200, done.text
    session = browser.get('/api/v1/session').json()
    assert session['authenticated'] and session['user']['username'] == 'erin' and session['role'] == 'member'
    replay = library.browser().get(f'/auth/oidc/callback?state={state}&code=abc', follow_redirects=False)
    assert replay.status_code == 401


def second_check(manager, monkeypatch, then):
    """Run ``then`` in a save that holds the registry's lock, at the check it makes there."""
    checks, check = [], manager.check_available

    def checked():
        checks.append(True)
        if len(checks) == 2:
            assert manager.registry.lock._is_owned()
            then()
        check()
    monkeypatch.setattr(manager, 'check_available', checked)


@pytest.mark.parametrize('name, method, path, body', [
    ('alice', 'PATCH', '/api/v1/adventures/{aid}/play', {'nicknames': False}),
    ('admin', 'PUT', '/api/v1/running-caps', {'server': 5})])
def test_a_save_and_a_new_admins_first_login_do_not_wait_for_each_other(
        library, people, monkeypatch, name, method, path, body):
    """The save holds the registry's lock and the login the accounts' lock. Both once wanted the other one next."""
    manager, provider = library.manager, Provider()
    manager.oidc = OIDC(provider.issuer, 'pokesim', 'secret', 'http://testserver/auth/oidc/callback',
                        transport=httpx.MockTransport(provider.handle))
    saver, browser = library.login(name), library.browser()
    query = parse_qs(urlsplit(browser.get('/auth/oidc/login', follow_redirects=False).headers['location']).query)
    now = int(time.time())
    provider.claims = {'iss': provider.issuer, 'sub': 'u-3', 'aud': 'pokesim', 'exp': now + 300, 'iat': now,
                       'nonce': query['nonce'][0], 'preferred_username': 'erin', 'groups': ['pokesim-admins']}
    logging_in, answers = threading.Event(), {}
    rebind = manager.auth.rebind_library_owner

    def rebound(*args):
        logging_in.set()
        return rebind(*args)
    monkeypatch.setattr(manager.auth, 'rebind_library_owner', rebound)

    def ask(key, send):
        thread = threading.Thread(target=lambda: answers.update({key: send()}), daemon=True)
        thread.start()
        return thread
    threads = []

    def log_in():
        # Only now, since the save needs the accounts' lock itself until it holds the registry's.
        threads.append(ask('login', lambda: browser.get(
            f'/auth/oidc/callback?state={query["state"][0]}&code=abc', follow_redirects=False)))
        assert logging_in.wait(10)
    second_check(manager, monkeypatch, log_in)
    ask('save', lambda: saver.request(method, path.format(aid=people.red), json=body)).join(20)
    for thread in threads:
        thread.join(20)
    assert {key: answer.status_code for key, answer in answers.items()} == {'save': 200, 'login': 200}


def test_the_first_admin_a_proxy_names_gets_the_library_without_the_accounts_lock(library, monkeypatch):
    registry, held = library.manager.registry, []
    rebind = registry.rebind_owners

    def rebound(*args):
        held.append(library.manager.auth.lock._is_owned())
        return rebind(*args)
    monkeypatch.setattr(registry, 'rebind_owners', rebound)
    library.manager.proxy_user('carol', 'admin')
    assert held == [False]


def test_a_proxy_role_that_changes_while_a_save_waits_is_not_applied_inside_it(library, people, monkeypatch):
    """Applying a role takes turns with trades, which take the registry's lock themselves."""
    from pokesim.app import ownership
    manager, held = library.manager, []
    manager.proxy = ProxyAuth('Remote-User', 's' * 20, '198.51.100.5/32', groups_header='Remote-Groups', gateways=set())
    browser = TestClient(library.app, client=('198.51.100.5', 50000), headers={
        'Remote-User': 'carol', 'Remote-Groups': 'pokesim-admins', ProxyAuth.SECRET_HEADER: 's' * 20})
    browser.headers['X-PokeSim-CSRF'] = browser.get('/api/v1/session').json()['csrf_token']
    carol = manager.auth.identity_user('proxy', 'header', 'carol')
    change = ownership.change_user

    def changed(*args, **kwargs):
        held.append(manager.registry.lock._is_owned())
        return change(*args, **kwargs)
    monkeypatch.setattr(ownership, 'change_user', changed)
    second_check(manager, monkeypatch, lambda: manager.auth.update_user(carol['id'], role='member'))
    assert browser.patch(f'/api/v1/adventures/{people.red}/play', json={'nicknames': False}).status_code == 200
    assert not any(held)
    assert browser.get('/api/v1/users').status_code == 200 and held == [False]


def test_oidc_refuses_a_token_for_another_login(library, people):
    import time
    provider = Provider()
    library.manager.oidc = OIDC(provider.issuer, 'pokesim', 'secret', 'http://testserver/auth/oidc/callback',
                                transport=httpx.MockTransport(provider.handle))
    browser = library.browser()
    query = parse_qs(urlsplit(browser.get('/auth/oidc/login', follow_redirects=False).headers['location']).query)
    now = int(time.time())
    provider.claims = {'iss': provider.issuer, 'sub': 'u-2', 'aud': 'pokesim', 'exp': now + 300,
                       'nonce': 'someone else', 'groups': ['pokesim']}
    refused = browser.get(f'/auth/oidc/callback?state={query["state"][0]}&code=abc', follow_redirects=False)
    assert refused.status_code == 401
    assert not browser.get('/api/v1/session').json()['authenticated']


def test_accounts_off_keeps_the_open_library(tmp_path, monkeypatch):
    manager = Manager(tmp_path, 'http://testserver')
    monkeypatch.setattr(manager, 'start', lambda: None)
    with TestClient(create_app(manager)) as client:
        session = client.get('/api/v1/session').json()
        assert session['auth'] == 'none' and session['authenticated']
        assert client.get('/api/v1/users').status_code == 200
        assert client.get('/login', follow_redirects=False).status_code == 303
