"""The request queue's API: what it shows, what an add is checked against, and who may edit."""
from dataclasses import replace
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from pokesim import config
from pokesim.planning import jobs, queue as record
from pokesim.runtime.trace import QueueHost
from pokesim.state.ledgers import INTERACTIONS
from pokesim.store import Store
from pokesim.trade import preferences
from pokesim.web import queue_routes
from pokesim.web.app import create_app
from pokesim.web.queue_routes import Pace
from pokesim.web.security import ROLE_HEADER, VIEWER_HEADER
from tests.fake_requests import SHINY_OFF, FakePolicy, evolve_options, hunt_options, place, train_options

EEVEE = {1: 0x66, 2: 133}


class Host(QueueHost):
    """An adventure of either generation with an Eevee in the party and two more in the first box."""

    executed_frames = 0
    speed = 1
    frozen = False

    def __init__(self, store, generation):
        self.generation, self.store, self.snapshot = generation, store, object()
        self.policy = FakePolicy(store)
        self.play_clock = SimpleNamespace(frames=5000)
        self.data = SimpleNamespace(game='gold', species={133: {'name': 'Eevee', 'dex': 133}}, item_names={}, items={})
        self.busy = None
        party = [{**self.mon(1), 'experience': {'total': 34 ** 3} if generation == 1 else 34 ** 3}]
        stored = [{**self.mon(2), 'box': 1, 'position': 1}, {**self.mon(3), 'box': 1, 'position': 2}]
        self.game = {'party': party, 'storage': {'pokemon': stored, 'box_counts': [2] + [0] * 11, 'active_box': 1}}

    def mon(self, number):
        return {'species': EEVEE[self.generation], 'dex': 133, 'name': 'Eevee', 'nick': 'EEVEE', 'level': 34,
                'trainer_id': 100 + number, 'dvs': [number] * 5, 'stat_exp': [0] * 5, 'moves': [33, 0, 0, 0],
                'experience': 34 ** 3, 'egg': False, 'held_item': 0, 'hp': 30, 'max_hp': 30}

    def status(self):
        return {'game': self.game, 'strategy': {'objective': None, 'collection': {'version': 'red'}}}

    def call(self, function, timeout=30):
        if self.busy:
            raise self.busy
        return function()


@pytest.fixture(params=[1, 2])
def host(request, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'VIEWER_ONLY', False)
    store = Store(tmp_path)
    if request.param == 2:
        # The Gen II payload needs a cartridge's own data for its stats, which the queue never reads.
        monkeypatch.setattr('pokesim.gen2.web.live_party', lambda party, data: party)
        monkeypatch.setattr('pokesim.gen2.web.live_status', lambda game, *args, **kwargs: {
            'party': [{**mon, 'slot': slot} for slot, mon in enumerate(game['party'], 1)], 'storage': game['storage']})
    yield Host(store, request.param)
    store.close()


@pytest.fixture
def client(host):
    with TestClient(create_app(host, host.store)) as client:
        yield client


def keys(host):
    return [mon['trade_key'] for mon in queue_routes.held(SimpleNamespace(emu=host, gen2=host.generation == 2))]


def add(client, kind='hunt', target=None, version=None, headers=None, **fields):
    seen = client.get('/api/queue').json()['version'] if version is None else version
    target = target if target is not None else {'species': 25, 'success': 'shiny'}
    return client.post('/api/queue', json={'op': 'add', 'version': seen, 'kind': kind, 'target': target, **fields},
                       headers=headers or {})


def reason(response, status=409):
    assert response.status_code == status, response.text
    return response.json()['detail']


def test_an_empty_queue_reads_as_editable_and_empty(client):
    assert client.get('/api/queue').json() == {'version': 0, 'requests': [], 'ended': [], 'editable': True}


@pytest.mark.parametrize('target,hours,label', [
    ({'success': 'any'}, 2, 'Hunt a Pikachu'),
    ({'success': 'shiny'}, None, 'Hunt a shiny Pikachu'),
    ({'success': 'dvs', 'rating': 3}, 2, 'Hunt a Pikachu with 3★ DVs or better'),
    ({'success': 'dvs', 'rating': 4}, 999, 'Hunt a Pikachu with perfect DVs'),
    ({'success': 'any', 'place': 'grass:83'}, 1, 'Hunt a Pikachu (Power Plant, grass)')])
def test_a_hunt_gets_its_label_and_the_hours_asked_for(client, host, target, hours, label):
    view = add(client, target={'species': 25, **target}, hours=hours).json()
    [row] = view['requests']
    assert (row['label'], row['hours'], row['encounters'], row['state']) == (label, hours, None, 'ready')
    assert row['target'] == {'species': 25, 'success': target['success'], 'rating': target.get('rating'),
                             'place': target.get('place'), 'method': 'wild'}
    assert view['editable'] and view['version'] == 1 and len(row['id']) == 8
    assert host.policy.asked == [('hunt', {'species': 25})]


def test_a_vowel_takes_an_in_the_label(client, host):
    host.policy.answers['hunt'] = hunt_options(name='Abra')
    assert add(client, target={'species': 63}).json()['requests'][0]['label'] == 'Hunt an Abra'


def test_training_and_evolving_name_the_pokemon_by_its_key_without_a_stamp(client, host):
    party, stored, _ = keys(host)
    add(client, 'train', {'key': stored, 'box': 1, 'position': 1, 'level': 50, 'evolve': False})
    view = add(client, 'evolve', {'key': party, 'position': 1, 'into': 134}).json()
    train, evolve = view['requests']
    assert train['label'] == 'Train Eevee to level 50 without evolving'
    # Neither has a limit to choose.
    assert train['hours'] == evolve['hours'] == 72
    assert train['level'] == evolve['level'] == 34
    assert train['target'] == {'key': preferences.tagged(stored), 'level': 50, 'evolve': False}
    assert evolve['label'] == 'Evolve Eevee into Vaporeon'
    assert evolve['target'] == {'key': preferences.tagged(party), 'into': 134, 'item': 32}
    assert host.policy.asked == [('train', {'key': stored, 'box': 1, 'position': 1}),
                                 ('evolve', {'key': party, 'box': None, 'position': 1})]


def test_a_pokemon_that_cannot_evolve_needs_no_promise_about_it(client, host):
    host.policy.answers['train'] = train_options(name='Snorlax', evolves=False)
    row = add(client, 'train', {'key': keys(host)[0], 'level': 100, 'evolve': False}).json()['requests'][0]
    assert row['label'] == 'Train Snorlax to level 100' and row['target']['evolve'] is True


def test_an_ended_request_can_be_added_again_as_it_was(client, host):
    stored = keys(host)[1]
    first = add(client, 'train', {'key': stored, 'level': 50, 'evolve': False}).json()['requests'][0]
    view = client.post('/api/queue', json={'op': 'cancel', 'version': 1, 'id': first['id']}).json()
    ended = view['ended'][0]
    assert ended['how'] == 'cancel' and ended['at'] == 5000
    again = add(client, 'train', ended['request']['target']).json()['requests'][0]
    assert {**again, 'id': ''} == {**first, 'id': ''}


@pytest.mark.parametrize('fields,why', [
    ({'target': {'species': 25, 'success': 'dvs', 'rating': 1}}, 'Choose a DV rating of 2, 3 or 4 stars'),
    ({'target': {'species': 25, 'success': 'dvs', 'rating': 5}}, 'Choose a DV rating of 2, 3 or 4 stars'),
    ({'target': {'species': 25, 'success': 'dvs', 'rating': True}}, 'Choose a DV rating of 2, 3 or 4 stars'),
    ({'target': {'species': 25, 'success': 'rare'}}, 'Choose any catch, a shiny or a DV rating'),
    ({'target': {'species': 0}}, 'Choose a Pokémon to hunt'),
    ({'target': {'species': 252}}, 'Choose a Pokémon to hunt'),
    ({'target': {'species': 25, 'place': 'grass:9'}}, 'Choose a place from the list'),
    ({'target': {'species': 25, 'place': 'super_rod:5'}}, 'Needs a Super Rod'),
    ({'kind': 'train', 'target': {'key': 'gone', 'level': 50}}, queue_routes.GONE),
    ({'kind': 'train', 'target': {'level': 50}}, 'Choose a Pokémon')])
def test_an_add_the_bot_does_not_offer_is_refused_with_the_reason(client, host, fields, why):
    assert reason(add(client, **fields)) == why
    assert not host.policy.requests


@pytest.mark.parametrize('fields', [{'hours': 0}, {'hours': 1000}, {'hours': 2.5}, {'hours': '3'}, {'hours': True}])
def test_hours_go_from_1_to_999(client, host, fields):
    assert reason(add(client, **fields), 400) == 'Choose from 1 to 999 game hours, or none'
    assert not host.policy.asked


@pytest.mark.parametrize('kind,wanted', [('train', {'level': 50}), ('evolve', {'into': 134})])
def test_a_pokemon_set_for_release_is_refused_until_that_is_cancelled(client, host, kind, wanted):
    stored = keys(host)[1]
    host.store.set_release_request(stored, 'release')
    assert reason(add(client, kind, {'key': stored, **wanted})) == queue_routes.RELEASING
    assert not host.policy.requests
    host.store.set_release_request(stored, '')
    assert add(client, kind, {'key': stored, **wanted}).status_code == 200


@pytest.mark.parametrize('encounters', [0, -5, 1.5, 'many', True, 1000001])
def test_encounters_go_from_1_to_a_million(client, encounters):
    assert reason(add(client, encounters=encounters), 400) == 'Choose from 1 to 1,000,000 encounters, or none'
    assert add(client, encounters=1).json()['requests'][0]['encounters'] == 1


def test_a_hunt_without_a_limit_ends_and_is_added_again_without_one(client):
    first = add(client, hours=None, encounters=500).json()['requests'][0]
    ended = client.post('/api/queue', json={'op': 'cancel', 'version': 1, 'id': first['id']}).json()['ended'][0]['request']
    assert (ended['hours'], ended['encounters']) == (None, 500)
    again = add(client, target=ended['target'], hours=ended['hours'], encounters=ended['encounters']).json()['requests'][0]
    assert {**again, 'id': ''} == {**first, 'id': ''}


def test_every_place_is_sent_and_checked_however_many_there_are(client, host):
    places = [place(f'grass:{n}', f'Route {n}, grass', n) for n in range(1, 41)]
    host.policy.answers['hunt'] = hunt_options(places=places)
    found = client.get('/api/queue/options?kind=hunt&species=25').json()
    assert [row['key'] for row in found['places']] == [row['key'] for row in places]
    row = add(client, target={'species': 25, 'place': 'grass:40'}).json()['requests'][0]
    assert row['target']['place'] == 'grass:40'


@pytest.mark.parametrize('kind,wanted', [('train', {'level': 50}), ('evolve', {'into': 134})])
def test_only_a_hunt_takes_a_number_of_encounters(client, host, kind, wanted):
    answer = add(client, kind, {'key': keys(host)[0], **wanted}, encounters=5)
    assert reason(answer, 400) == 'Only a hunt can stop after a number of encounters'
    assert not host.policy.requests


def test_a_pokemon_that_only_evolves_by_trade_takes_no_request(client, host):
    host.policy.answers['evolve'] = evolve_options(choices=[], trade=['Alakazam'])
    key = keys(host)[0]
    found = client.get('/api/queue/options', params={'kind': 'evolve', 'key': key}).json()
    assert found['offered'] and found['trade'] == ['Alakazam']
    assert reason(add(client, 'evolve', {'key': key, 'into': 65})) == 'Choose an evolution from the list'


def test_a_blocked_choice_is_refused_with_its_reason(client, host):
    answers = host.policy.answers
    answers['hunt'] = hunt_options(success={'shiny': SHINY_OFF, 'dvs4': SHINY_OFF})
    assert reason(add(client)) == SHINY_OFF
    assert reason(add(client, target={'species': 25, 'success': 'dvs', 'rating': 4})) == SHINY_OFF
    assert add(client, target={'species': 25, 'success': 'dvs', 'rating': 3}).status_code == 200
    answers['hunt'] = hunt_options(places=[place('grass:51', 'Viridian Forest, grass', blocked={'shiny': SHINY_OFF})])
    assert reason(add(client, target={'species': 26, 'success': 'shiny', 'place': 'grass:51'})) == SHINY_OFF
    answers['hunt'] = hunt_options(offered=False)
    assert reason(add(client, target={'species': 150})) == 'The bot cannot do this for this Pokémon'
    answers['hunt'] = hunt_options(why='Catch it once first')
    assert reason(add(client, target={'species': 26})) == 'Catch it once first'
    key = keys(host)[0]
    assert reason(add(client, 'evolve', {'key': key, 'into': 136})) == 'No shop sells a Fire Stone here'
    assert reason(add(client, 'evolve', {'key': key, 'into': 1})) == 'Choose an evolution from the list'
    assert reason(add(client, 'train', {'key': key, 'level': 55})) == 'Choose a level from the list'


def test_two_pokemon_a_key_cannot_tell_apart_are_refused_with_the_reason(client, host, monkeypatch):
    monkeypatch.setattr(preferences, 'stamp', lambda mon: 'same')
    first, second = host.game['storage']['pokemon']
    second.update({**first, 'position': 2, 'level': 50, 'moves': [1, 2, 3, 4], 'stat_exp': [9] * 5})
    key = keys(host)[1]
    found = client.get('/api/queue/options', params={'kind': 'train', 'key': key, 'box': 1, 'position': 2}).json()
    assert found['offered'] and "can't be picked out safely" in found['why']
    assert reason(add(client, 'train', {'key': key, 'level': 50})) == found['why']
    assert add(client, 'train', {'key': keys(host)[0], 'level': 50}).status_code == 200


def test_a_pokemon_held_for_a_trade_is_refused(client, host):
    party, stored, _ = keys(host)
    host.store.set('interaction_preparation', {'id': 't', 'phase': 'travelling', 'trade_key': stored})
    assert reason(add(client, 'train', {'key': stored, 'level': 50})) == queue_routes.IN_TRADE
    assert add(client, 'train', {'key': party, 'level': 50}).status_code == 200
    host.store.set('interaction_preparation', {'id': 't', 'phase': 'ready', 'trade_key': stored})
    host.store.set(INTERACTIONS + 't', {'id': 't', 'selected_key': stored})
    host.store.set('trade_hold', {'id': 't'})
    assert reason(add(client, 'train', {'key': stored, 'level': 50})) == queue_routes.IN_TRADE
    host.store.set('trade_hold', None)
    assert add(client, 'train', {'key': stored, 'level': 50}).status_code == 200


def test_one_request_per_species_and_a_full_queue(client):
    add(client)
    assert reason(add(client)) == record.TWICE
    for species in range(1, 20):
        assert add(client, target={'species': species}).status_code == 200
    assert reason(add(client, target={'species': 30})) == record.FULL


def test_moving_and_cancelling_answer_with_the_new_queue(client):
    for species in (1, 2, 3):
        view = add(client, target={'species': species}).json()
    first, second, third = (row['id'] for row in view['requests'])

    def edit(**fields):
        return client.post('/api/queue', json={'version': client.get('/api/queue').json()['version'], **fields})
    moved = edit(op='move', id=third, place=0).json()
    assert [row['id'] for row in moved['requests']] == [third, first, second]
    left = edit(op='cancel', id=first).json()
    assert [row['id'] for row in left['requests']] == [third, second]
    assert reason(edit(op='cancel', id=first)) == record.GONE
    assert reason(edit(op='move', id=second), 400) == 'Choose a request in the queue'
    assert reason(edit(op='cancel'), 400) == 'Choose a request in the queue'
    assert edit(op='shuffle').status_code == 422


def test_an_edit_of_an_older_queue_answers_409_with_the_queue_of_now(client):
    add(client)
    late = add(client, target={'species': 7}, version=0)
    assert reason(late) == record.STALE
    assert late.json()['queue'] == client.get('/api/queue').json()
    assert [row['target']['species'] for row in late.json()['queue']['requests']] == [25]
    missing = client.post('/api/queue', json={'op': 'cancel', 'id': 'x'})
    assert reason(missing, 400) == 'Send the version of the queue you saw'


def test_a_marathon_is_asked_for_once_and_has_no_limit(client):
    [row] = add(client, 'marathon', {}).json()['requests']
    assert (row['kind'], row['label'], row['target'], row['hours']) == ('marathon', 'Run the marathon', {}, None)
    assert add(client, 'marathon', {}).status_code == 409
    assert len(client.get('/api/queue').json()['requests']) == 1


def test_a_skipped_request_goes_behind_the_others(client):
    first = add(client).json()['requests'][0]['id']
    version = add(client, target={'species': 129, 'success': 'any'}).json()['version']
    rows = client.post('/api/queue', json={'op': 'skip', 'version': version, 'id': first}).json()['requests']
    assert [row['id'] for row in rows].index(first) == 1


@pytest.fixture
def own(host):
    """The bot trains, and two jobs follow."""
    host.snapshot = SimpleNamespace(valid=True, in_battle=False)
    first, *later = (replace(job, turn=job.id) for job in (
        jobs.train('Eevee', 133, 50, 'key'), jobs.catch('Abra', 63, False), jobs.better('Kangaskhan', 115)))
    host.policy.now, host.policy.ranked = jobs.Now(first), tuple(later)
    host.policy.jobs.tick(host.policy, host.snapshot)
    return [first.id, *(job.id for job in later)]


def steer(client, op, ident, **kwargs):
    return client.post('/api/queue/jobs', json={'op': op, 'id': ident}, **kwargs)


def test_the_bots_jobs_are_moved_up_and_skipped(client, own):
    train, abra, better = own
    assert [row['id'] for row in steer(client, 'up', better).json()['jobs']] == [train, better, abra]
    assert reason(steer(client, 'up', better)) == jobs.NEXT
    assert [row['id'] for row in steer(client, 'skip', better).json()['jobs']] == [train, abra, better]
    assert steer(client, 'skip', train).json()['jobs'][0]['state'] == 'leaving'
    assert reason(steer(client, 'skip', 'gone')) == jobs.GONE
    assert steer(client, 'down', abra).status_code == 422


@pytest.mark.parametrize('role,status', [('manager', 200), ('player', 403), ('viewer', 403)])
def test_only_the_owner_and_managers_steer_the_bots_jobs(client, host, own, role, status):
    assert steer(client, 'skip', own[1], headers={ROLE_HEADER: role}).status_code == status
    assert len(host.policy.steered) == (status == 200)


@pytest.mark.parametrize('role,edits', [('manager', True), ('player', False), ('viewer', False)])
def test_only_the_owner_and_managers_edit_and_everyone_reads(client, host, role, edits):
    headers = {ROLE_HEADER: role}
    assert client.get('/api/queue', headers=headers).json()['editable'] is edits
    assert client.get('/api/queue/options?kind=hunt&species=25', headers=headers).status_code == 200
    assert add(client, headers=headers).status_code == (200 if edits else 403)
    assert len(host.policy.requests) == int(edits)


def test_a_view_link_and_a_view_only_instance_only_read(client, host, monkeypatch):
    assert client.get('/api/queue', headers={VIEWER_HEADER: '1'}).json()['editable'] is False
    assert add(client, headers={VIEWER_HEADER: '1'}).status_code == 403
    monkeypatch.setattr(config, 'VIEWER_ONLY', True)
    assert client.get('/api/queue').json()['editable'] is False
    assert add(client).status_code == 403
    assert not host.policy.requests


def test_the_options_say_what_is_already_queued(client, host):
    party, stored, _ = keys(host)
    url = '/api/queue/options'
    assert client.get(url, params={'kind': 'hunt', 'species': 25}).json()['queued'] is None
    hunt = add(client).json()['requests'][0]['id']
    train = add(client, 'train', {'key': stored, 'level': 50}).json()['requests'][1]['id']
    assert client.get(url, params={'kind': 'hunt', 'species': 25}).json() == {
        **hunt_options(), 'queued': hunt, 'speed': 1}
    asked = {'key': stored, 'box': 1, 'position': 1}
    assert client.get(url, params={'kind': 'train', **asked}).json()['queued'] == train
    assert client.get(url, params={'kind': 'evolve', **asked}).json() == {**evolve_options(), 'queued': None, 'speed': 1}
    assert client.get(url, params={'kind': 'train', 'key': party, 'position': 1}).json()['queued'] is None
    assert reason(client.get(url, params={'kind': 'train', 'key': 'gone'})) == queue_routes.GONE
    assert client.get(url, params={'kind': 'breed', 'species': 25}).status_code == 422


@pytest.mark.parametrize('error,why', [(TimeoutError('The operation is still pending'), 'The game is busy. Try again in a moment.'),
                                       (RuntimeError('The emulator is not running'), 'The emulator is not running')])
def test_a_game_that_does_not_answer_gives_a_reason(client, host, error, why):
    host.busy = error
    assert reason(add(client)) == why
    assert reason(client.get('/api/queue/options?kind=hunt&species=25')) == why
    assert client.get('/api/queue').status_code == 200


def test_a_stopped_adventure_shows_its_queue_and_takes_no_edit(host):
    host.policy.requests.edit({'op': 'add', 'request': {
        'id': 'a', 'kind': 'hunt', 'label': 'Hunt', 'hours': 1, 'target': {'species': 25}}})
    host.frozen, host.busy = True, RuntimeError('The emulator is not running')
    with TestClient(create_app(host, host.store)) as client:
        view = client.get('/api/queue').json()
        assert [row['id'] for row in view['requests']] == ['a'] and view['editable'] is False
        assert client.get('/api/queue/options?kind=hunt&species=25').json()['queued'] == 'a'
        assert 'Start it' in reason(add(client))


def test_the_live_state_carries_the_queue_without_a_store_read(client, host, monkeypatch):
    add(client)
    host.policy.requests.wait(host.policy.requests.queue.requests[0].id, 'After the Champion')
    reads = []
    monkeypatch.setattr(host.store, 'get', lambda key, *rest: reads.append(key))
    for path in ('/api/state', '/api/state?view=live'):
        plan = client.get(path).json()['strategy']
        [row] = plan['queue']['requests']
        assert (row['state'], row['why']) == ('waiting', 'After the Champion')
        assert plan['queue']['editable'] is True and 'pin' not in plan
    assert record.KEY not in reads


def test_a_queued_pokemon_is_not_released_by_the_pc_page(client, host):
    _, stored, other = keys(host)
    add(client, 'train', {'key': stored, 'level': 50})
    asked = []
    host.request_release = lambda *args: asked.append(args) or 'release'
    body = {'key': stored, 'box': 1, 'position': 1}
    assert reason(client.post('/api/pc/release', json=body)) == record.QUEUED
    assert client.post('/api/pc/release', json={'key': other, 'box': 1, 'position': 2}).status_code == 200
    assert asked == [(0, 1, other, '')]


def test_the_pin_and_its_goal_list_are_gone(client):
    assert client.get('/api/goals').status_code == 404
    assert client.post('/api/control', json={'action': 'pin_goal', 'value': 'hunt'}).status_code == 400


def test_the_pace_is_measured_between_two_looks_and_starts_from_the_speed_set():
    now = SimpleNamespace(at=100.0)
    emu = SimpleNamespace(executed_frames=0, speed=2)
    pace = Pace(emu, clock=lambda: now.at)
    assert pace.read() == 2
    now.at, emu.executed_frames = 101, 900
    assert pace.read() == 2
    now.at, emu.executed_frames = 110, 4800
    assert pace.read() == 8
    # A restart counts from zero again, and an old look says nothing about now.
    emu.executed_frames = 60
    assert pace.read() == 2
    now.at = 1000
    assert pace.read() == 2
    emu.speed = 0
    now.at += 1
    assert pace.read() is None
