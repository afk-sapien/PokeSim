import hashlib
import json
import logging
import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from pokesim.app.loops import Loop
from pokesim.app.manager import Manager, create_app
from pokesim.app.registry import identifier
from pokesim.app.supervisor import AdventureRunning
from pokesim import desktop_setup


@pytest.fixture
def client(tmp_path, monkeypatch):
    manager = Manager(tmp_path, 'http://testserver')
    monkeypatch.setattr(manager, 'start', lambda: None)
    with TestClient(create_app(manager)) as client:
        yield client, manager


def test_readiness_names_a_frozen_monitor_and_a_dead_loop(client):
    client, manager = client
    # Loops that have not started yet are no reason to fail readiness.
    assert client.get('/health/ready').status_code == 200
    monitor = manager.supervisor.monitor
    monitor.thread = SimpleNamespace(is_alive=lambda: True)
    # A clock that stands still, so a slow request cannot make the age read 201 seconds.
    now = monitor.clock()
    monitor.clock = lambda: now
    monitor.heartbeat = now - 200
    try:
        frozen = client.get('/health/ready')
        assert frozen.status_code == 503
        assert frozen.json()['problems'] == ['adventure-supervisor has made no progress for 200 seconds']
        manager.watchdog.loop = Loop('library-watchdog', lambda: None, 60, lambda seconds: True)
        manager.watchdog.loop.thread = SimpleNamespace(is_alive=lambda: False)
        monitor.beat()
        response = client.get('/health/ready')
        assert response.status_code == 503
        assert response.json() == {'ok': False, 'problems': ['library-watchdog stopped']}
    finally:
        monitor.thread = None
        manager.watchdog.loop = None


def test_health_answers_while_a_backup_holds_the_registry(client):
    client, manager = client
    application = manager.registry.setting('application_id')
    answers = {}

    def ask():
        answers['live'] = client.get('/health/live')
        answers['ready'] = client.get('/health/ready')

    # A backup holds the maintenance lock and the registry's lock while it copies and zips the library.
    with manager.maintenance, manager.registry.lock:
        manager.suspended = True
        try:
            asking = threading.Thread(target=ask, daemon=True)
            asking.start()
            asking.join(3)
            answered = not asking.is_alive()
        finally:
            manager.suspended = False
    asking.join(10)
    assert answered, 'the health checks waited for the backup'
    assert answers['live'].json() == {'ok': True, 'application_id': application}
    assert answers['ready'].status_code == 200 and answers['ready'].json()['ok'] is True


def test_readiness_holds_while_the_monitor_waits_behind_a_long_backup(client):
    client, manager = client
    monitor = manager.supervisor.monitor
    monitor.thread = SimpleNamespace(is_alive=lambda: True)
    # The monitor's pass waits for the registry's lock. Copying and zipping a library of 5 GB held it
    # for 146 seconds, and starting its workers again takes about 10 seconds each. The monitor's clock stands still,
    # so the time the requests take never shows in the age (201 seconds on a slow runner, run 50217549847).
    now = monitor.clock()
    monitor.clock = lambda: now
    monitor.heartbeat = now - 200
    try:
        with manager.maintenance, manager.registry.lock:
            manager.suspended = True
            try:
                waiting = client.get('/health/ready')
                monitor.thread = SimpleNamespace(is_alive=lambda: False)
                dead = client.get('/health/ready')
            finally:
                manager.suspended = False
        assert waiting.status_code == 200, waiting.json()
        assert dead.json()['problems'] == ['adventure-supervisor stopped']
        monitor.thread = SimpleNamespace(is_alive=lambda: True)
        assert client.get('/health/ready').json()['problems'] == ['adventure-supervisor has made no progress for 200 seconds']
    finally:
        monitor.thread = None


def login(client, manager):
    response = client.get('/api/v1/session')
    assert response.status_code == 200
    return {'X-PokeSim-CSRF': response.json()['csrf_token']}


def test_keyless_library_retains_request_boundaries(client):
    client, manager = client
    assert client.get('/').status_code == 200
    assert client.get('/health/ready').json() == {'ok': True}
    assert client.get('/api/v1/adventures').json() == {'adventures': [], 'attention': {'enabled': True, 'problems': []}}
    assert not (manager.root / 'owner.token').exists()
    assert 'Owner key' not in client.get('/').text
    assert client.get('/api/v1/session', headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    headers = login(client, manager)
    assert client.get('/api/v1/adventures').json()['adventures'] == []
    assert client.patch('/api/v1/settings', json={'max_running': 3}).status_code == 403
    assert client.patch('/api/v1/settings', json={'max_running': 3}, headers=headers).status_code == 409
    assert client.patch('/api/v1/settings', json={'max_running': 2}, headers={**headers, 'Origin': 'https://evil.example'}).status_code == 403
    assert client.get('/api/v1/settings', headers={'Host': 'evil.example'}).status_code == 403
    assert client.patch('/api/v1/settings', json={'max_running': 2}, headers={**headers, 'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert client.get('/api/v1/session').json()['csrf_token'] == headers['X-PokeSim-CSRF']
    assert client.cookies.get('pokesim_session')


def test_library_upload_reuse_same_version_and_stopped_page(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    raw = b'private-test-rom'
    monkeypatch.setitem(desktop_setup.ROM_NAMES, hashlib.sha1(raw).hexdigest(), 'Pokémon Red')
    oversize = client.post('/api/v1/assets/rom', content=b'x' * (desktop_setup.MAX_ROM + 1), headers=headers)
    assert oversize.status_code == 413 and 'too large' in oversize.json()['detail']
    rom = client.post('/api/v1/assets/rom', content=raw, headers=headers).json()
    created = []
    for name in ('Red A', 'Red B'):
        payload = {'name': name, 'rom_id': rom['id'], 'starter': 'random', 'request_id': identifier()}
        response = client.post('/api/v1/adventures', json=payload, headers=headers)
        assert response.status_code == 200, response.text
        row = response.json()
        assert row['settings']['league_rewards'] is True
        assert row['settings']['mew_event'] is True
        assert client.post('/api/v1/adventures', json=payload, headers=headers).json()['id'] == row['id']
        created.append(row)
    assert len(client.get('/api/v1/adventures').json()['adventures']) == 2
    assert created[0]['id'] != created[1]['id']
    assert client.get(created[0]['url']).status_code == 200
    assert client.get(created[0]['url'] + 'internal/health').status_code == 404
    assert client.get(created[0]['url'] + 'api/trade').status_code == 404
    assert client.post(f"/api/v1/adventures/{created[0]['id']}/archive", json={}, headers=headers).json()['archived']


def test_reward_defaults_respect_explicit_choices_and_existing_adventures(client):
    client, manager = client
    headers = login(client, manager)
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    response = client.post('/api/v1/adventures', headers=headers, json={
        'name': 'No gifts', 'rom_id': 'fixture-rom',
        'league_rewards': False, 'mew_event': False,
    })
    assert response.status_code == 200
    row = response.json()
    route = f"/api/v1/adventures/{row['id']}"
    edited = client.patch(route, headers=headers, json={'settings': {'auto_start': True}}).json()
    assert edited['settings']['league_rewards'] is False
    assert edited['settings']['mew_event'] is False
    legacy = manager.registry.create('Existing', 'fixture-rom', {}, identifier())
    response = client.patch(f"/api/v1/adventures/{legacy['id']}", headers=headers,
                            json={'settings': {'auto_start': True}})
    assert response.status_code == 200
    assert not response.json()['settings'].get('league_rewards', False)
    assert not response.json()['settings'].get('mew_event', False)


def test_full_backup_and_verified_restore(client, tmp_path):
    client, manager = client
    headers = login(client, manager)
    response = client.post('/api/v1/backups', json={}, headers=headers)
    assert response.status_code == 200, response.text
    backup = response.json()
    assert client.get('/api/v1/backups/' + backup['id'] + '/download').status_code == 200
    from pokesim.app.backup import restore_backup
    target = tmp_path / 'restored'
    restore_backup(backup['path'], target)
    assert (target / 'app.sqlite').is_file()
    assert not (target / 'owner.token').exists()


def test_expired_browser_session_is_recreated_without_login(client):
    client, manager = client
    headers = login(client, manager)
    for session in manager.sessions.values():
        session['expires'] = 0
    assert client.patch('/api/v1/settings', json={'max_running': 3}, headers=headers).status_code == 403
    replacement = login(client, manager)
    assert replacement != headers
    assert client.patch('/api/v1/settings', json={'max_running': 3}, headers=replacement).status_code == 409


def test_csrf_token_from_another_browser_cannot_authorize_a_write(client):
    client, manager = client
    first = login(client, manager)
    client.cookies.clear()
    second = login(client, manager)
    assert first != second
    assert client.patch('/api/v1/settings', json={'max_running': 3}, headers=first).status_code == 403
    assert client.patch('/api/v1/settings', json={'max_running': 3}, headers=second).status_code == 409


def test_shared_portraits_work_for_new_adventures_and_allow_local_overrides(client):
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    shared = manager.assets.root / 'sprites'
    shared.mkdir(parents=True)
    (shared / '25.png').write_bytes(b'shared portrait')
    first = manager.registry.create('First', 'fixture-rom', {'starter': 'random'}, identifier())
    second = manager.registry.create('Later', 'fixture-rom', {'starter': 'random'}, identifier())
    for row in (first, second):
        response = client.get(f'/games/{row["id"]}/sprites/25.png')
        assert response.headers['content-type'] == 'image/png'
        assert response.content == b'shared portrait'
        assert response.headers['cache-control'] == 'private, no-cache'
    custom = manager.root / 'adventures' / first['id'] / 'sprites'
    custom.mkdir()
    (custom / '25.png').write_bytes(b'custom portrait')
    assert client.get(f'/games/{first["id"]}/sprites/25.png').content == b'custom portrait'
    assert client.get(f'/games/{second["id"]}/sprites/25.png').content == b'shared portrait'
    assert client.get(f'/games/{second["id"]}/sprites/0.png').status_code == 404
    assert client.get(f'/games/{second["id"]}/sprites/252.png').status_code == 404


def test_gen2_portraits_cover_all_251_species(client):
    client, manager = client
    manager.registry.add_rom('fixture-silver', 'sha1', 'silver')
    folder = manager.assets.root / 'sprites' / 'silver'
    folder.mkdir(parents=True)
    (folder / '25.png').write_bytes(b'silver 25')
    (folder / '251.png').write_bytes(b'silver 251')
    row = manager.registry.create('Gen Two', 'fixture-silver', {'starter': 'random'}, identifier())
    for dex, body in ((25, b'silver 25'), (251, b'silver 251')):
        response = client.get(f'/games/{row["id"]}/sprites/{dex}.png')
        assert response.status_code == 200 and response.content == body
    assert client.get(f'/games/{row["id"]}/sprites/252.png').status_code == 404


def test_game_trading_stays_scoped_and_available_when_stopped(client):
    client, manager = client
    registry = manager.registry
    registry.add_rom('fixture-rom', 'sha1', 'red')
    a, b, c = [registry.create(name, 'fixture-rom', {}, identifier())
               for name in ('First Red', 'Second Red', 'Third Red')]
    def transaction(left, right, phase, decision=None):
        row = registry.create_transaction(identifier(), {'participants': [left['id'], right['id']],
            'left_id': left['id'], 'right_id': right['id']})
        return registry.update_transaction(row['id'], phase=phase, decision=decision)
    done = transaction(a, b, 'completed', 'COMMIT')
    transaction(a, b, 'aborted', 'ABORT')
    active = transaction(b, c, 'preparing')
    # Two thousand commits that each wait for the disk took most of this test. The rows are the
    # same without that wait, and the library waits for the disk again before the pages read them.
    registry.db.execute('PRAGMA synchronous=OFF')
    for _ in range(1001):
        transaction(b, c, 'completed', 'COMMIT')
    registry.db.execute('PRAGMA synchronous=FULL')
    base = f'/games/{a["id"]}'
    response = client.get(base + '/trading', follow_redirects=False)
    assert response.status_code == 200
    assert 'location' not in response.headers
    assert 'First Red' in response.text
    assert f'href="{base}/trading"' in response.text
    # The switch, then a Make a trade tab and a History tab. Locks are set on the PC page.
    assert response.text.count('role="tab"') == 2 and 'id="tab-auto"' not in response.text
    assert 'id="tab-make"' in response.text and 'id="tab-history"' in response.text
    assert 'id="auto-switch"' in response.text and 'id="make-trade"' in response.text and 'id="trade-history"' in response.text
    assert f'href="{base}/pc"' in response.text
    assert f'href="{base}/pc?scope=all"' not in response.text
    assert 'href="/trading"' not in response.text
    for asset in ('adventure-trading.js', 'trade-progress.js', 'routes.js', 'tokens.css', 'panel.css', 'panel.js', 'panel-trading.css', 'trade-ui.js', 'trade-tabs.js',
                  'mon-grid.js', 'mon-grid.css', 'types.js', 'types.css'):
        assert client.get(base + '/static/' + asset).status_code == 200
    data = client.get(base + '/api/interactions').json()
    assert data['adventure']['id'] == a['id']
    assert data['active'] == []
    assert [row['id'] for row in data['history']] == [done['id']]
    assert data['history'][0]['peer_name'] == 'Second Red'
    second = client.get(f'/games/{b["id"]}/api/interactions').json()
    assert second['adventure']['id'] == b['id']
    assert len(second['history']) == 20
    assert [row['id'] for row in second['active']] == [active['id']]
    assert second['active'][0]['peer_name'] == 'Third Red'
    assert client.get('/trading').status_code == 200
    assert client.get('/games/' + 'f' * 32 + '/api/interactions').status_code == 404


def test_speed_is_independent_and_editable_while_running(client):
    client, manager = client
    headers = login(client, manager)
    from pokesim.nicknames import NICKNAME_FIELDS
    assert set(client.get('/api/v1/settings').json()) == {'data_dir', 'app_revision', 'pages_revision',
                                                          'nickname_catalog', *NICKNAME_FIELDS}
    for data in ({'speed': 4}, {'max_running': 3}):
        assert client.patch('/api/v1/settings', json=data, headers=headers).status_code == 409
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    first = manager.registry.create('Red', 'fixture-rom', {'speed': 8}, identifier())
    second = manager.registry.create('Blue', 'fixture-rom', {'speed': 2}, identifier())
    manager.registry.transition(first['id'], 'running', 'test setup')
    route = '/api/v1/adventures/' + first['id']
    for value in (0, 0.5, 1, 4, 16):
        response = client.patch(route, json={'settings': {'speed': value}}, headers=headers)
        assert response.status_code == 200
        assert response.json()['settings']['speed'] == value
        assert manager.registry.adventure(second['id'])['settings']['speed'] == 2
    for value in (True, '0', -1, 17, 0.01, None):
        assert client.patch(route, json={'settings': {'speed': value}}, headers=headers).status_code == 409
    assert client.patch(route, json={'settings': {'speed': 4}}).status_code == 403
    assert client.patch(route, json={'settings': {'starter': 'squirtle'}}, headers=headers).status_code == 409


def test_event_retention_is_configurable_per_adventure():
    """Every notable event stores a full save state, so the journal grows ~40 MB an hour.

    The setting existed in the runtime and was validated there, but the Library's own
    whitelist left it out, so a managed adventure could never bound its own history.
    """
    settings = Manager.validate_adventure_settings({'event_retention_days': 30})
    assert settings['event_retention_days'] == 30
    assert Manager.validate_adventure_settings({'event_retention_days': 0})['event_retention_days'] == 0
    for invalid in (-1, 40000, 'thirty', 1.5):
        with pytest.raises(ValueError):
            Manager.validate_adventure_settings({'event_retention_days': invalid})


def test_runtime_accepts_the_retention_setting_the_library_now_sends(tmp_path):
    """The supervisor passes adventure settings straight into the worker bootstrap."""
    from pokesim.runtime.settings import SimulationSettings

    rom = tmp_path / 'rom.gb'
    rom.write_bytes(b'\x00')
    settings = SimulationSettings(rom_path=str(rom), data_dir=str(tmp_path),
                                  game_data_dir=str(tmp_path), event_retention_days=30)
    assert settings.event_retention_days == 30


def test_legendary_return_interval_validation():
    from pokesim.app.manager import Manager
    assert Manager.validate_adventure_settings({'legendary_return_steps': 0})['legendary_return_steps'] == 0
    assert Manager.validate_adventure_settings({'legendary_return_steps': 1000000})['legendary_return_steps'] == 1000000
    for value in (-1, True, 0.5, '1000000', 1000000001):
        with pytest.raises(ValueError):
            Manager.validate_adventure_settings({'legendary_return_steps': value})


def test_library_resources_are_live_and_not_written_to_adventure_records(client, monkeypatch):
    browser, manager = client
    manager.registry.add_rom('usage-rom', 'sha1', 'red')
    row = manager.registry.create('Resource check', 'usage-rom', {}, identifier())
    usage = {'cpu_percent': 75.2, 'memory_bytes': 123456789}
    monkeypatch.setattr(manager.supervisor, 'resources', lambda aid: usage)
    assert browser.get('/api/v1/adventures').json()['adventures'][0]['resources'] == usage
    assert browser.get('/api/v1/adventures/' + row['id']).json()['resources'] == usage
    assert 'resources' not in manager.registry.adventure(row['id'])
    monkeypatch.setattr(manager.supervisor, 'resources', lambda aid: None)
    assert browser.get('/api/v1/adventures/' + row['id']).json()['resources'] is None


@pytest.mark.parametrize('field', ['event_return_steps', 'mew_return_steps'])
def test_walking_reward_interval_validation(field):
    from pokesim.app.manager import Manager
    assert Manager.validate_adventure_settings({field: 0})[field] == 0
    assert Manager.validate_adventure_settings({field: 100000})[field] == 100000
    for value in (-1, True, 1.5, '100000', 1000000001):
        with pytest.raises(ValueError):
            Manager.validate_adventure_settings({field: value})


def test_walking_reward_choice_validation():
    from pokesim.app.manager import Manager
    for field, choices in {'fossil_preference': ('auto', 'helix', 'dome', 'amber'),
                           'dojo_preference': ('auto', 'hitmonlee', 'hitmonchan')}.items():
        for choice in choices:
            assert Manager.validate_adventure_settings({field: choice})[field] == choice
        with pytest.raises(ValueError):
            Manager.validate_adventure_settings({field: 'random-garbage'})


# The fields a 0.7.16 worker knows. It refuses to start with any other under nickname_parts.
RELEASED_NICKNAME_FIELDS = ('nickname_prefixes', 'nickname_suffixes', 'nickname_names', 'nickname_excluded_prefixes',
                            'nickname_excluded_suffixes', 'nickname_excluded_names')


def test_saved_marker_words_reach_workers_and_an_older_release_still_starts(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    monkeypatch.setattr(manager.supervisor, 'update_nicknames', lambda: [])
    from pokesim.nicknames import SPECIAL_WORDS
    payload = {'nickname_prefixes': ['SPICY'], 'nickname_suffixes': [], 'nickname_shiny_prefixes': ['RARE'],
               'nickname_shiny_suffixes': []}
    assert client.patch('/api/v1/settings', json=payload, headers=headers).status_code == 200
    assert set(manager.registry.setting('nickname_parts')) == set(RELEASED_NICKNAME_FIELDS)
    # A later save that names no marker words keeps them, the emptied list too.
    plain = {'nickname_prefixes': ['SPICY'], 'nickname_suffixes': []}
    assert client.patch('/api/v1/settings', json=plain, headers=headers).status_code == 200
    expected = {**{field: list(words) for field, words in SPECIAL_WORDS.items()}, **payload}
    monkeypatch.setattr(manager.supervisor.assets, 'rom_path', lambda rom_id: 'game.gb')
    sent = []
    manager.supervisor.sync_nicknames(SimpleNamespace(url='http://worker', request=lambda *args, **_: sent.append(args[2])))
    for parts in (client.get('/api/v1/settings').json(), sent[0],
                  manager.supervisor._settings('a' * 32, {'settings': {}, 'rom_id': 'rom'})):
        assert {field: parts[field] for field in expected} == expected


def test_global_nickname_settings_are_validated_persisted_and_reset(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    calls = []
    monkeypatch.setattr(manager.supervisor, 'update_nicknames', lambda: calls.append(True) or ['reconnecting'])
    payload = {'nickname_prefixes': [' spicy ', 'SPICY'], 'nickname_suffixes': ['goose']}
    assert client.patch('/api/v1/settings', json=payload).status_code == 403
    result = client.patch('/api/v1/settings', json=payload, headers=headers)
    assert result.status_code == 200
    assert result.json()['pending'] == ['reconnecting']
    saved = manager.registry.setting('nickname_parts')
    assert saved == {**dict.fromkeys(RELEASED_NICKNAME_FIELDS, []),
                     'nickname_prefixes': ['SPICY'], 'nickname_suffixes': ['GOOSE']}
    assert client.get('/api/v1/settings').json()['nickname_prefixes'] == ['SPICY']
    assert client.patch('/api/v1/settings', json={**payload, 'speed': 4}, headers=headers).status_code == 409
    assert client.patch('/api/v1/settings', json={**payload, 'nickname_prefixes': ['<script>']}, headers=headers).status_code == 409
    assert manager.registry.setting('nickname_parts') == saved
    result = client.patch('/api/v1/settings', json={'nickname_prefixes': [], 'nickname_suffixes': []}, headers=headers)
    assert result.status_code == 200 and len(calls) == 2


def test_an_empty_nickname_pool_is_saved(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    monkeypatch.setattr(manager.supervisor, 'update_nicknames', lambda: [])
    from pokesim.nicknames import CURATED_NAMES, NAME_PREFIXES
    payload = {'nickname_prefixes': [], 'nickname_suffixes': [], 'nickname_excluded_prefixes': list(NAME_PREFIXES),
               'nickname_excluded_names': list(CURATED_NAMES)}
    result = client.patch('/api/v1/settings', json=payload, headers=headers)
    assert result.status_code == 200
    assert manager.registry.setting('nickname_parts')['nickname_excluded_names'] == list(CURATED_NAMES)


def test_play_settings_save_running_or_stopped_and_push_live(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    pushed = []
    monkeypatch.setattr(manager.supervisor, 'push_play', lambda aid: pushed.append(aid) or False)
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    row = client.post('/api/v1/adventures', headers=headers, json={'name': 'Plain names', 'rom_id': 'fixture-rom'}).json()
    assert 'nicknames' not in row['settings']
    route = f"/api/v1/adventures/{row['id']}/play"
    assert client.patch(route, json={'nicknames': False}).status_code == 403
    for bad in ({'nicknames': 0}, {'nicknames': 'off'}, {'nicknames': None}, {'play_style': 'fast'},
                {'nicknames': False, 'speed': 4}, {}):
        assert client.patch(route, headers=headers, json=bad).status_code == 409
    assert client.patch(route, headers=headers, json=[False]).status_code == 400
    assert pushed == []
    stopped = client.patch(route, headers=headers, json={'nicknames': False})
    assert stopped.status_code == 200 and stopped.json()['settings']['nicknames'] is False
    assert stopped.json()['play_pending'] is False and pushed == [row['id']]
    manager.registry.transition(row['id'], 'running', 'test setup')
    # The general settings route still keeps play settings to the play route while running.
    assert client.patch(f"/api/v1/adventures/{row['id']}", headers=headers,
                        json={'settings': {'nicknames': True}}).status_code == 409
    running = client.patch(route, headers=headers, json={'nicknames': True})
    # On is stored as absent, so older releases still open the adventure.
    assert running.status_code == 200 and 'nicknames' not in running.json()['settings']
    assert pushed == [row['id'], row['id']]
    assert manager.registry.adventure(row['id'])['settings'].get('nicknames', True) is True


def test_battle_animations_start_from_the_server_default_and_change_live(client, monkeypatch):
    from pokesim import config
    client, manager = client
    headers = login(client, manager)
    pushed = []
    monkeypatch.setattr(manager.supervisor, 'push_play', lambda aid: pushed.append(aid) or False)
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')

    def create(name, **choices):
        return client.post('/api/v1/adventures', headers=headers, json={'name': name, 'rom_id': 'fixture-rom', **choices})
    # The new adventure form reads the server's default, and an adventure created without a choice takes it.
    monkeypatch.setattr(config, 'BATTLE_ANIMATIONS', False)
    assert client.get('/api/v1/cartridges', headers=headers).json()['battle_animations'] is False
    quiet = create('Quiet').json()
    assert quiet['settings']['battle_animations'] is False
    # On is stored as absent, so older releases still open the adventure.
    assert 'battle_animations' not in create('Shown', battle_animations=True).json()['settings']
    monkeypatch.setattr(config, 'BATTLE_ANIMATIONS', True)
    assert client.get('/api/v1/cartridges', headers=headers).json()['battle_animations'] is True
    assert 'battle_animations' not in create('Default').json()['settings']
    assert create('Odd', battle_animations='off').status_code == 409
    # A running adventure takes the switch through the play route, and the worker gets it live.
    manager.registry.transition(quiet['id'], 'running', 'test setup')
    route = f"/api/v1/adventures/{quiet['id']}/play"
    assert client.patch(route, headers=headers, json={'battle_animations': 1}).status_code == 409
    on = client.patch(route, headers=headers, json={'battle_animations': True})
    assert on.status_code == 200 and 'battle_animations' not in on.json()['settings']
    off = client.patch(route, headers=headers, json={'battle_animations': False, 'nicknames': False})
    assert off.status_code == 200 and off.json()['settings']['battle_animations'] is False
    assert off.json()['settings']['nicknames'] is False
    assert pushed == [quiet['id'], quiet['id']]


def test_a_stored_play_style_is_dropped_and_the_route_takes_only_nicknames(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    pushed = []
    monkeypatch.setattr(manager.supervisor, 'push_play', lambda aid: pushed.append(aid) or False)
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    row = client.post('/api/v1/adventures', headers=headers,
                      json={'name': 'Story run', 'rom_id': 'fixture-rom', 'play_style': 'story'}).json()
    assert 'play_style' not in row['settings']
    # An adventure saved by a release with play styles loads as every other adventure does.
    stored = manager.registry.update(row['id'], settings={**row['settings'], 'play_style': 'collector'})
    assert stored['settings'] == row['settings']
    assert 'play_style' not in manager.registry.adventure(row['id'])['settings']
    assert 'play_style' not in client.get(f"/api/v1/adventures/{row['id']}", headers=headers).json()['settings']
    assert manager.validate_adventure_settings({'play_style': 'story', 'speed': 2})['speed'] == 2
    route = f"/api/v1/adventures/{row['id']}/play"
    for bad in ({'play_style': 'story'}, {'play_style': 'balanced'}, {'nicknames': False, 'play_style': 'story'}):
        response = client.patch(route, headers=headers, json=bad)
        assert response.status_code == 409 and 'Change only these play settings: nicknames' in response.text
    assert pushed == []
    names = client.patch(route, headers=headers, json={'nicknames': False})
    assert names.status_code == 200 and names.json()['settings'] == {**row['settings'], 'nicknames': False}
    assert pushed == [row['id']]
    general = client.patch(f"/api/v1/adventures/{row['id']}", headers=headers,
                           json={'settings': {'play_style': 'story'}})
    assert general.status_code == 200 and 'play_style' not in general.json()['settings']


def test_create_saves_normalized_intro_names_and_rejects_later_edits(client):
    client, manager = client
    headers = login(client, manager)
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    payload = {'name': 'Custom intro', 'rom_id': 'fixture-rom', 'trainer_name': ' ty ',
               'rival_name': 'gary', 'request_id': identifier()}
    row = client.post('/api/v1/adventures', headers=headers, json=payload).json()
    assert row['settings']['trainer_name'] == 'TY'
    assert row['settings']['rival_name'] == 'GARY'
    assert client.post('/api/v1/adventures', headers=headers, json=payload).json()['id'] == row['id']
    assert manager.registry.adventure(row['id'])['settings']['trainer_name'] == 'TY'
    response = client.patch(f"/api/v1/adventures/{row['id']}", headers=headers,
                            json={'settings': {'trainer_name': 'ASH'}})
    assert response.status_code == 409
    for bad in ('TOOLONGGG', 'A B', 'ASH!', 'ß', None, 5):
        response = client.post('/api/v1/adventures', headers=headers,
                               json={**payload, 'request_id': identifier(), 'rival_name': bad})
        assert response.status_code == 409
    assert len(manager.registry.adventures()) == 1


def test_stopped_adventure_pages_come_from_a_read_only_view(client, monkeypatch):
    import httpx
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    adventure = manager.registry.create('Stopped Red', 'fixture-rom', {}, identifier())
    assert manager.registry.adventure(adventure['id'])['state'] == 'stopped'
    child = SimpleNamespace(url='http://viewer', token='viewer-token')
    opened = []
    monkeypatch.setattr(manager.supervisor, 'viewer', lambda aid: opened.append(aid) or child)
    monkeypatch.setattr(manager.supervisor, 'child', lambda aid: pytest.fail('a stopped adventure has no worker'))
    def worker(request):
        assert request.headers['authorization'] == 'Bearer viewer-token'
        assert (request.method, request.url.path) in {('GET', '/api/state'), ('POST', '/api/export-save')}
        return httpx.Response(200, json={'stopped': True})
    client.app.state.children = httpx.AsyncClient(transport=httpx.MockTransport(worker))
    base = f'/games/{adventure["id"]}'
    assert client.get(base + '/api/state').json() == {'stopped': True}
    assert opened == [adventure['id']]
    assert client.post(base + '/api/control', json={'action': 'pause'}).status_code in {403, 409}
    assert opened == [adventure['id']]
    # Downloading the save changes nothing, so the same view serves it.
    csrf = client.get('/api/v1/session').json()['csrf_token']
    headers = {'origin': 'http://testserver', 'x-pokesim-csrf': csrf}
    assert client.post(base + '/api/export-save', headers=headers).status_code == 200
    assert opened == [adventure['id']] * 2
    monkeypatch.setattr(manager.supervisor, 'viewer', lambda aid: (_ for _ in ()).throw(RuntimeError('no save')))
    assert client.get(base + '/api/state').status_code == 409
    refused = client.post(base + '/api/export-save', headers=headers)
    assert refused.status_code == 409 and 'no save to download' in refused.json()['detail']


def test_a_starting_adventure_asks_for_a_retry_without_a_traceback(client, monkeypatch, caplog):
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    adventure = manager.registry.create('Starting Red', 'fixture-rom', {}, identifier())
    monkeypatch.setattr(manager.supervisor, 'viewer',
                        lambda aid: (_ for _ in ()).throw(AdventureRunning('This adventure is running')))
    base = f'/games/{adventure["id"]}'
    with caplog.at_level(logging.INFO, logger='pokesim.app.manager'):
        api = client.get(base + '/api/state')
        page = client.get(base + '/')
    assert api.status_code == page.status_code == 503
    assert api.headers['Retry-After'] == page.headers['Retry-After'] == '2'
    assert 'starting' in page.text
    starting = [record for record in caplog.records if 'is starting' in record.getMessage()]
    assert len(starting) == 2 and not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize('path', ['stream', 'preview', 'api/export-save'])
def test_a_stop_ends_open_screens_and_lets_a_download_finish(tmp_path, monkeypatch, path):
    """uvicorn waits up to 60 s for open requests before any game saves, and a screen never ends by
    itself, so a stop with a game page open took a minute. Screens end once the server is stopping;
    a download already under way still arrives whole."""
    import httpx
    manager = Manager(tmp_path, 'http://testserver')
    monkeypatch.setattr(manager, 'start', lambda: None)
    stop = threading.Event()
    with TestClient(create_app(manager, stopping=stop.is_set)) as client:
        manager.registry.add_rom('fixture-rom', 'sha1', 'red')
        aid = manager.registry.create('Red', 'fixture-rom', {}, identifier())['id']
        manager.registry.transition(aid, 'running', 'test setup')
        monkeypatch.setattr(manager.supervisor, 'child', lambda aid: SimpleNamespace(url='http://worker', token='t'))

        async def frames():
            # The worker sends a frame, the stop comes, and five more follow.
            yield b'--frame\r\n1'
            stop.set()
            for _ in range(5):
                yield b'--frame\r\n2'
        client.app.state.children = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=frames())))
        if path == 'stream' or path == 'api/export-save':
            # A save export is a POST the library passes through to the worker, as the page sends it.
            body = client.request('GET' if path == 'stream' else 'POST', f'/games/{aid}/{path}',
                                  headers=login(client, manager)).content
            assert body.count(b'--frame') == (1 if path == 'stream' else 6)
            return
        # A trade's preview comes from its files, so the test sends the stop itself, and only the trade's
        # decision, made by the backstop, would end a preview that ignores the stop.
        manager.registry.create_transaction(tid := identifier(), {'participants': [aid, 'other'],
                                                                  'attempt_id': 'attempt'})
        outputs = tmp_path / 'interactions' / tid / 'attempts' / 'attempt' / 'outputs'
        outputs.mkdir(parents=True)
        (outputs / 'left.jpg').write_bytes(b'jpeg')
        # The preview reads the trade before each frame, so the stop comes with the first frame. A stop
        # 0.3 s after the request began came before any frame on a busy machine.
        read = manager.registry.transaction

        def stop_with_the_first_frame(key):
            stop.set()
            return read(key)

        monkeypatch.setattr(manager.registry, 'transaction', stop_with_the_first_frame)
        backstop = threading.Timer(10, manager.registry.update_transaction, (tid,), {'decision': 'ABORT'})
        backstop.start()
        body = client.get(f'/games/{aid}/stream').content
        backstop.cancel()
        assert body.count(b'--frame') == 1 and read(tid)['decision'] is None


def test_audio_proxy_preserves_pcm_metadata_and_adventure_boundary(client, monkeypatch):
    import httpx
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    adventure = manager.registry.create('Audio Red', 'fixture-rom', {}, identifier())
    manager.registry.transition(adventure['id'], 'running', 'test setup')
    child = SimpleNamespace(url='http://worker', token='private-worker-token')
    monkeypatch.setattr(manager.supervisor, 'child', lambda aid: child)
    def worker(request):
        assert request.url.path == '/api/audio'
        assert request.url.query == b'after=7'
        assert request.headers['authorization'] == 'Bearer private-worker-token'
        return httpx.Response(200, content=b'\x01\x02' * 800, headers={
            'Content-Type': 'application/octet-stream', 'Cache-Control': 'no-store',
            'X-Audio-State': 'playing', 'X-Audio-Rate': '48000', 'X-Audio-Sequence': '8',
            'X-Audio-Speed': '16', 'X-Audio-Mode': 'manual', 'X-Audio-Dropped': '3',
            'X-Private-Worker': 'must-not-leak',
        })
    client.app.state.children = httpx.AsyncClient(transport=httpx.MockTransport(worker))
    path = f'/games/{adventure["id"]}/api/audio?after=7'
    response = client.get(path)
    assert response.status_code == 200
    assert response.content == b'\x01\x02' * 800
    assert response.headers['X-Audio-State'] == 'playing'
    assert response.headers['X-Audio-Rate'] == '48000'
    assert response.headers['X-Audio-Sequence'] == '8'
    assert response.headers['X-Audio-Speed'] == '16'
    assert response.headers['X-Audio-Mode'] == 'manual' and response.headers['X-Audio-Dropped'] == '3'
    assert 'X-Private-Worker' not in response.headers
    assert client.get(path, headers={'Origin': 'https://elsewhere.invalid'}).status_code == 403
    manager.registry.transition(adventure['id'], 'stopped', 'test setup')
    assert client.get(path).status_code == 409


def test_palette_changes_live_and_requires_valid_authorized_settings(client, monkeypatch):
    client, manager = client
    headers = login(client, manager)
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    row = manager.registry.create('Red', 'fixture-rom', {}, identifier())
    manager.registry.transition(row['id'], 'running', 'test setup')
    route = '/api/v1/adventures/' + row['id']
    calls = []
    def push(aid):
        calls.append((aid, manager.registry.adventure(aid)['settings']['palette']))
        return True
    monkeypatch.setattr(manager.supervisor, 'push_palette', push)
    response = client.patch(route, json={'settings': {'palette': 'blue'}}, headers=headers)
    assert response.status_code == 200
    assert response.json()['palette_pending'] is True
    assert response.json()['state'] == 'running'
    assert calls == [(row['id'], 'blue')]
    for value in ('invalid', None, [], True):
        assert client.patch(route, json={'settings': {'palette': value}}, headers=headers).status_code == 409
    assert client.patch(route, json={'settings': {'palette': 'red'}}).status_code == 403
    assert manager.registry.adventure(row['id'])['settings']['palette'] == 'blue'
    assert len(calls) == 1


def test_the_retired_trade_picker_redirects_and_its_admin_api_is_gone(client):
    client, manager = client
    headers = login(client, manager)
    # The library has no trading page. Old links land on the library itself.
    for old in ('/trade', '/trading', '/trading?view=history'):
        moved = client.get(old, follow_redirects=False)
        assert moved.status_code == 308 and moved.headers['location'] == '/'
    page = client.get('/').text
    assert 'data-view="trading"' not in page and 'href="/trading"' not in page and 'id="trade-queued"' not in page
    assert 'trade-tabs.js' not in page and 'trade-builder' not in page
    assert client.get('/api/v1/interactions/manual-trades/options').status_code == 404
    assert client.post('/api/v1/interactions/manual-trades', json={}, headers=headers).status_code in {404, 405}
    assert client.get(f'/api/v1/adventures/{identifier()}/trade-inventory').status_code == 404


def test_a_slow_game_trade_history_does_not_stall_the_library(client, monkeypatch):
    """The game proxy shares one event loop with every page of every adventure."""
    import asyncio
    import threading
    import httpx
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    row = manager.registry.create('Red', 'fixture-rom', {}, identifier())
    entered, release, held = threading.Event(), threading.Event(), []
    def slow_status(aid, watcher=False):
        entered.set()
        # True when the test let it go, after the other page answered. A call that held the event
        # loop would stop that page until this wait ran out.
        held.append(release.wait(60))
        return {'adventure': {'id': aid}, 'active': [], 'history': [], 'recent_failures': [], 'attention': None}
    monkeypatch.setattr(manager.coordinator, 'adventure_status', slow_status)

    async def run():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as browser:
            slow = asyncio.create_task(browser.get(f'/games/{row["id"]}/api/interactions'))
            assert await asyncio.to_thread(entered.wait, 60)
            other = await browser.get(f'/games/{row["id"]}/trading')
            release.set()
            return other, await slow
    other, slow = asyncio.run(run())
    assert other.status_code == 200 and held == [True]
    assert slow.status_code == 200 and slow.json()['adventure']['id'] == row['id']


class Watched:
    """The registry's lock, counting the threads that come to take it."""
    def __init__(self, lock):
        self.lock, self.waiting = lock, threading.Semaphore(0)

    def __enter__(self):
        if not self.lock._is_owned():
            self.waiting.release()
        return self.lock.__enter__()

    def __exit__(self, *error):
        return self.lock.__exit__(*error)

    def __getattr__(self, name):
        return getattr(self.lock, name)


def during_a_backup(client, manager, monkeypatch, *requests, meanwhile=lambda: None):
    """Send ``requests``, each (method, path, body), while another thread holds the registry's lock as a backup
    does. Once each waits for the lock, ask for another page, run ``meanwhile`` in the thread that holds the
    lock, and let go. Returns the answers, and fails when the other page had to wait too."""
    import asyncio
    import httpx
    headers, cookies = dict(client.headers) | login(client, manager), dict(client.cookies)
    locked, release, held, lock = threading.Event(), threading.Event(), [], Watched(manager.registry.lock)

    def backup():
        with lock.lock:
            locked.set()
            # True when the test let it go, after the other page answered.
            held.append(release.wait(5))
            meanwhile()

    async def run():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://testserver', headers=headers,
                                     cookies=cookies) as browser:
            writes = [asyncio.create_task(browser.request(method, path, json=body)) for method, path, body in requests]
            for _ in writes:
                assert await asyncio.to_thread(lock.waiting.acquire, timeout=60)
            other = await browser.get('/health/live')
            release.set()
            return other, await asyncio.gather(*writes)

    holder = threading.Thread(target=backup)
    holder.start()
    assert locked.wait(60)
    monkeypatch.setattr(manager.registry, 'lock', lock)
    other, answers = asyncio.run(run())
    holder.join()
    assert other.status_code == 200 and held == [True]
    return answers


@pytest.fixture
def adventure(client, monkeypatch):
    """The Library's client and manager, and one stopped Red adventure in it. Starts change the registry only."""
    client, manager = client
    manager.registry.add_rom('fixture-rom', 'sha1', 'red')
    monkeypatch.setattr(manager, 'background', lambda function, *args: None)
    return SimpleNamespace(client=client, manager=manager, id=manager.registry.create('Red', 'fixture-rom', {}, identifier())['id'])


@pytest.mark.parametrize('method, path, body', [
    ('PUT', '/api/v1/running-caps', {'server': 2}),
    ('PATCH', '/api/v1/settings', {'nickname_prefixes': ['SIR'], 'nickname_suffixes': []}),
    ('POST', '/api/v1/adventures', {'name': 'Blue', 'rom_id': 'fixture-rom'}),
    ('PATCH', '/api/v1/adventures/{aid}', {'name': 'Renamed'}),
    ('PATCH', '/api/v1/adventures/{aid}/play', {'nicknames': False}),
    ('PATCH', '/api/v1/adventures/{aid}/speed', {'speed': 2}),
    ('POST', '/api/v1/adventures/{aid}/start', {}),
    ('POST', '/api/v1/adventures/{aid}/stop', {}),
    ('POST', '/api/v1/portraits/community', {}),
    ('POST', '/api/v1/item-artwork/install', {}),
])
def test_a_write_that_waits_for_a_backup_does_not_stall_the_library(adventure, monkeypatch, method, path, body):
    """A backup holds the registry's lock until it is done, and may take it just after a request passed the check."""
    # An installed pack is only switched on, which is one saved setting.
    monkeypatch.setattr('pokesim.app.portrait_packs.PortraitPacks.installed', lambda self: True)
    write, = during_a_backup(adventure.client, adventure.manager, monkeypatch, (method, path.format(aid=adventure.id), body))
    assert write.status_code == 200, write.text


@pytest.mark.parametrize('action, held_by_a_trade', [('start', False), ('stop', False), ('stop', True)])
def test_start_and_stop_write_nothing_on_the_event_loop(adventure, monkeypatch, action, held_by_a_trade):
    """Each write after the first can wait for a backup too."""
    import asyncio
    registry, wrote = adventure.manager.registry, []
    monkeypatch.setattr(adventure.manager.coordinator, 'reserved', lambda aid: held_by_a_trade)

    def off_the_loop(name, write):
        def checked(*args, **kwargs):
            with pytest.raises(RuntimeError):
                asyncio.get_running_loop()
            wrote.append(name)
            return write(*args, **kwargs)
        return checked
    for name in ('request_lifecycle', 'transition', 'update'):
        monkeypatch.setattr(registry, name, off_the_loop(name, getattr(registry, name)))
    answer = adventure.client.post(f'/api/v1/adventures/{adventure.id}/{action}', json={},
                                   headers=login(adventure.client, adventure.manager))
    assert answer.status_code == 200
    assert wrote == ['request_lifecycle', *(['transition'] if action == 'start' else ['update'] if held_by_a_trade else [])]
    if held_by_a_trade:
        assert answer.json()['summary']['message'] == 'Will stop after the pending trade is resolved'


def test_stop_answers_while_starts_and_trades_fill_the_background_pool(adventure):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    import httpx
    client, manager = adventure.client, adventure.manager
    headers, cookies, release = login(client, manager), dict(client.cookies), threading.Event()

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        busy = loop.run_in_executor(None, release.wait, 60)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app), base_url='http://testserver',
                                         headers=headers, cookies=cookies) as browser:
                async with asyncio.timeout(20):
                    return await browser.post(f'/api/v1/adventures/{adventure.id}/stop', json={})
        finally:
            release.set()
            await busy
    assert asyncio.run(run()).status_code == 200


def test_two_settings_saved_at_once_are_both_kept(adventure, monkeypatch):
    path = f'/api/v1/adventures/{adventure.id}'
    answers = during_a_backup(adventure.client, adventure.manager, monkeypatch, ('PATCH', path + '/speed', {'speed': 2}),
                              ('PATCH', path + '/play', {'nicknames': False}),
                              ('PATCH', path, {'settings': {'auto_start': True}}))
    assert [answer.status_code for answer in answers] == [200, 200, 200]
    settings = adventure.manager.registry.adventure(adventure.id)['settings']
    assert (settings['speed'], settings.get('nicknames'), settings.get('auto_start')) == (2, False, True)


def test_two_nickname_lists_saved_at_once_are_both_kept(adventure, monkeypatch):
    from pokesim.nicknames import saved_parts
    base = {'nickname_prefixes': [], 'nickname_suffixes': []}
    answers = during_a_backup(adventure.client, adventure.manager, monkeypatch,
                              ('PATCH', '/api/v1/settings', {**base, 'nickname_names': ['PEBBLE']}),
                              ('PATCH', '/api/v1/settings', {**base, 'nickname_excluded_names': ['ROCKY']}))
    assert [answer.status_code for answer in answers] == [200, 200]
    parts = saved_parts(adventure.manager.registry)
    assert parts['nickname_names'] == ['PEBBLE'] and parts['nickname_excluded_names'] == ['ROCKY']


@pytest.mark.parametrize('path, body', [('', {'name': 'Renamed'}), ('/play', {'nicknames': False}), ('/speed', {'speed': 2})])
def test_a_trade_that_starts_while_a_save_waits_still_freezes_the_settings(adventure, monkeypatch, path, body):
    before = adventure.manager.registry.adventure(adventure.id)
    trades = []
    monkeypatch.setattr(adventure.manager.coordinator, 'reserved', lambda aid: bool(trades))
    answer, = during_a_backup(adventure.client, adventure.manager, monkeypatch,
                              ('PATCH', f'/api/v1/adventures/{adventure.id}{path}', body), meanwhile=lambda: trades.append(True))
    assert answer.status_code == 409 and 'frozen' in answer.json()['detail']
    after = adventure.manager.registry.adventure(adventure.id)
    assert (after['name'], after['settings']) == (before['name'], before['settings'])


def test_an_adventure_that_starts_while_its_settings_wait_keeps_them(adventure, monkeypatch):
    registry = adventure.manager.registry

    def started():
        registry.transition(adventure.id, 'starting', 'test')
        registry.transition(adventure.id, 'running', 'test')
    answer, = during_a_backup(adventure.client, adventure.manager, monkeypatch,
                              ('PATCH', f'/api/v1/adventures/{adventure.id}', {'settings': {'starter': 'squirtle'}}), meanwhile=started)
    assert answer.status_code == 409 and 'Stop the adventure' in answer.json()['detail']


def test_running_caps_do_not_change_during_a_backup(client):
    client, manager = client
    headers = login(client, manager)
    manager.suspended = True
    try:
        assert client.put('/api/v1/running-caps', json={'server': 2}, headers=headers).status_code == 409
    finally:
        manager.suspended = False
    assert client.put('/api/v1/running-caps', json={'server': 2}, headers=headers).json()['server'] == 2
