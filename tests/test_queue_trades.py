"""The request queue and trading keep off each other's Pokémon."""
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from pokesim.gen2 import trading
from pokesim.planning.queue import QUEUED
from pokesim.runtime import preparation
from pokesim.runtime.participant import Participant
from pokesim.runtime.requests import Requests
from pokesim.trade.preferences import TWIN, alike, base, identity
from tests.fake_requests import fill, train

from test_accounts import library, people  # noqa: F401  (fixtures)
from test_duplicates import snapshot
from test_gen2_trade_listings import boxed, emu as gen2_emu  # noqa: F401  (fixture)
from test_managed_coordinator import setup  # noqa: F401  (fixture)
from test_preparation import participant, storage_menu, storage_step  # noqa: F401  (fixture)
from test_preparation_storage_cleanup import full_storage, own_policy
from test_trade_offers import offer_request, offers  # noqa: F401  (fixture)


def queue_for(*mons):
    return SimpleNamespace(requests=fill(Requests(), *(train(str(n), mon) for n, mon in enumerate(mons))))


def test_gen1_keeps_a_queued_pokemon_out_of_every_trade(participant):  # noqa: F811
    emu, snap, candidate = participant
    other = replace(candidate, position=1, level=19, trainer_id=303)
    held = replace(snapshot([candidate, other], party=snap.party), map=174)
    emu.status, emu.policy = lambda: {'game': held.to_dict()}, queue_for()
    owner = Participant(SimpleNamespace(store=emu.store, emulator=emu), SimpleNamespace(adventure_id='red', generation=1))
    offered = [row['position'] for row in owner.inventory()['offers']]
    emu.policy = queue_for(asdict(other), asdict(snap.party[0]))
    assert 2 in offered and [row['position'] for row in owner.inventory()['offers']] == [n for n in offered if n != 2]
    blocked = {(row['location'], row['slot']): row['blocked'] for row in owner.manual_inventory()['pokemon']}
    assert blocked == {('party', 1): QUEUED, ('box', 1): '', ('box', 2): QUEUED}
    with pytest.raises(ValueError, match='request queue'):
        owner.manual_choice(identity(asdict(other)))


def test_gen2_keeps_a_queued_pokemon_out_of_every_trade(gen2_emu, tmp_path, monkeypatch):  # noqa: F811
    from pokesim.store import Store
    rows = [boxed(1, 1, dex=1, trainer_id=3, dvs=[3] * 5), boxed(2, 2, dex=4, trainer_id=4, dvs=[4] * 5),
            boxed(4, 3, dex=4, trainer_id=5, dvs=[5] * 5)]
    party = [{'species': 9, 'dex': 9, 'slot': 1, 'trainer_id': 1, 'dvs': [1] * 5},
             {'species': 9, 'dex': 9, 'slot': 2, 'trainer_id': 2, 'dvs': [2] * 5}]
    payload = {'party': party, 'storage': {'pokemon': rows}}
    monkeypatch.setattr(trading, 'live_status', lambda *args: payload)
    monkeypatch.setattr(trading, 'unlocked', lambda *args: False)
    monkeypatch.setattr(trading, 'Memory', lambda *args: None)
    gen2_emu.policy.requests = fill(Requests(), train('a', rows[0]), train('b', party[1]))
    assert [row['position'] for row in trading.offers(gen2_emu, payload)] == [3]
    gen2_emu.snapshot.party = [SimpleNamespace(species=9, egg=False)] * 2
    vars(gen2_emu).update(paused=False, manual_mode=False, pb=SimpleNamespace(memory=b''), status=dict)
    store = Store(tmp_path)
    owner = trading.Participant(SimpleNamespace(store=store, emulator=gen2_emu), SimpleNamespace(adventure_id='gold', generation=2))
    monkeypatch.setattr(trading, 'capsule_reason', lambda *args: '')
    blocked = {(row['location'], row['slot']): row['blocked'] for row in owner.manual_inventory()['pokemon']}
    store.close()
    assert blocked == {('party', 1): '', ('party', 2): QUEUED, ('box', 1): QUEUED, ('box', 2): '', ('box', 3): ''}


def test_a_queued_pokemon_is_never_the_spare_a_trade_releases_for_room(participant):  # noqa: F811
    emu, snap, candidate = participant
    policy, full = own_policy(emu), full_storage(snap, candidate)
    preparation.begin(emu, identity(asdict(candidate)), 'transaction-1')
    emu.snapshot, emu.policy = full, queue_for(asdict(full.stored_details[1]))
    assert emu.preparation._storage_preferences()[identity(asdict(full.stored_details[1]))]['state'] == 'locked'
    everyone = queue_for(*map(asdict, full.stored_details))
    emu.policy = policy
    assert preparation.room_for(emu, preparation.with_queued_kept({}, full, queue_for()))(None)
    assert not preparation.room_for(emu, preparation.with_queued_kept({}, full, everyone))(None)


def test_making_room_for_a_trade_never_weakens_what_keeps_a_pokemon(participant):  # noqa: F811
    from pokecore.identity import dex_of
    emu, snap, candidate = participant
    own_policy(emu)
    full = full_storage(snap, candidate)
    locked, picked = (identity(asdict(mon)) for mon in full.stored_details[1:3])
    emu.store.set_trade_preference(locked, {'state': 'locked'})
    # One is in an open offer and both are of a species the other game lacks.
    preparation.begin(emu, identity(asdict(candidate)), 'transaction-1', protect=[locked, picked],
                      wished=[dex_of(asdict(full.stored_details[1]))])
    emu.snapshot = full
    assert emu.preparation._storage_preferences()[locked]['state'] == 'locked'
    # The third copy is the one a visit would release, and neither it nor the Pokémon this trade sends may go.
    assert storage_step(emu.preparation, full, storage_menu(2)) is None
    assert 'no unprotected spare duplicate' in emu.store.get(preparation.KEY)['error'] and picked != locked


def test_two_keys_name_one_pokemon_through_a_twin_that_joins_it():
    plain, twin, other = 'f', f'f{TWIN}n1{TWIN}9', f'f{TWIN}n2'
    assert base(twin) == plain
    assert alike(plain, twin) and alike(twin, f'f{TWIN}n1') and not alike(twin, other)
    assert not alike('g', twin) and not alike(None, plain) and not alike(plain, '')


def test_the_library_names_the_trade_that_has_a_pokemon(offers):  # noqa: F811
    left, right = offers.data['left_id'], offers.data['right_id']
    trading_of = offers.coordinator.trading
    assert trading_of(left, '0') == ''
    offer = offers.manager.offers.create(offer_request(offers))
    assert 'open trade offer' in trading_of(left, '0') and 'open trade offer' in trading_of(right, '1')
    assert trading_of(left, '1') == '' == trading_of(right, '0')
    offers.manager.offers.decline(offer['id'])
    assert trading_of(left, '0') == ''
    accepted = offers.manager.offers.accept(offers.manager.offers.create(offer_request(offers))['id'])
    assert 'waits in line' in trading_of(left, '0')
    assert offers.coordinator.manual_status(accepted['manual_id'])
    assert offers.coordinator.drain_manual()['phase'] == 'completed'
    assert trading_of(left, '0') == ''


def test_the_library_names_a_trade_under_way(setup):  # noqa: F811
    sides = {name: value for name, value in setup.data.items() if name != 'request_id'}
    setup.registry.create_transaction(setup.data['request_id'], {
        'participants': [sides['left_id'], sides['right_id']], **sides})
    assert 'under way' in setup.coordinator.trading(setup.data['left_id'], '0')
    assert setup.coordinator.trading(setup.data['left_id'], '9') == ''


def test_an_add_is_checked_against_trades_before_the_game_and_a_trade_blocks_no_edit(library, people, monkeypatch):  # noqa: F811
    manager, asked = library.manager, []
    monkeypatch.setattr(manager.coordinator, 'reserved', lambda aid: True)
    monkeypatch.setattr(manager.coordinator, 'trading', lambda aid, key: asked.append((aid, key)) or (
        'In an open trade offer' if key == 'k' else ''))
    alice = library.login('alice')
    url = f'/games/{people.red}/api/queue'

    def add(target, op='add'):
        return alice.post(url, json={'op': op, 'version': 0, 'kind': 'train', 'target': target})
    refused = add({'key': 'k', 'level': 50})
    assert refused.status_code == 409 and refused.json()['detail'] == 'In an open trade offer'
    assert not library.forwarded and asked == [(people.red, 'k')]
    for answer in (add({'key': 'other', 'level': 50}), add({'species': 25}), add(None, op='cancel'), add('k')):
        assert answer.status_code == 200, answer.text
    assert alice.post(url + '/jobs', json={'op': 'skip', 'id': 'catch:63'}).status_code == 200
    assert [request.url.path for request in library.forwarded] == ['/api/queue'] * 4 + ['/api/queue/jobs']
    assert alice.post(f'/games/{people.red}/api/control', json={'action': 'pause'}).status_code == 409


@pytest.mark.parametrize('role,status', [('manager', 200), ('player', 403), ('viewer', 403)])
def test_the_library_lets_only_the_owner_and_managers_edit(library, people, role, status):  # noqa: F811
    library.manager.auth.grant(people.red, people.bob['id'], role, people.alice['id'])
    bob, url = library.login('bob'), f'/games/{people.red}/api/queue'
    assert bob.get(url).status_code == bob.get(url + '/options?kind=hunt&species=25').status_code == 200
    assert bob.post(url, json={'op': 'cancel', 'version': 0, 'id': 'a'}).status_code == status
    assert bob.post(url + '/jobs', json={'op': 'skip', 'id': 'a'}).status_code == status
    assert library.browser().get(url).status_code == 401
