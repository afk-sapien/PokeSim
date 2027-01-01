"""The Gen II trading view lists every Pokémon, so the PC popup can show any trade state."""
from types import SimpleNamespace

import pytest

from pokesim.gen2 import trading
from pokecore.gen2 import breeding


def boxed(species, position, **extra):
    return {'species': species, 'box': 1, 'position': position, 'trade_key': f'k{position}',
            'trade_preference': 'auto', 'dvs': (8,) * 5, 'stat_exp': (0,) * 5, **extra}


@pytest.fixture
def emu(monkeypatch):
    monkeypatch.setattr(trading, 'available_trade_item', lambda *args, **kwargs: 0)
    monkeypatch.setattr(trading, 'compatible', lambda *args: True)
    monkeypatch.setattr(trading, 'evolved_species', lambda *args: None)
    monkeypatch.setattr(breeding, 'breeding_stock', lambda data, species: {2})
    stored = tuple(SimpleNamespace(box=0, position=i, held_item=0) for i in range(8))
    policy = SimpleNamespace(collection={}, in_league=lambda snapshot: False)
    return SimpleNamespace(snapshot=SimpleNamespace(items=(), stored=stored), policy=policy, data=None)


def payload():
    return {'party': [{'species': 9, 'slot': 1, 'trade_key': 'p1', 'trade_preference': 'auto'}],
            'storage': {'pokemon': [
                boxed(1, 1), boxed(2, 2), boxed(3, 3, shiny=True), boxed(4, 4, dvs=(15,) * 5),
                boxed(5, 5, trade_preference='locked'), boxed(6, 6, stat_exp=(20000, 0, 0, 0, 0)),
                boxed(7, 7, egg=True), boxed(8, 8, trade_preference='offered', stat_exp=(65535,) * 5)]}}


def test_every_party_and_boxed_pokemon_has_a_trade_state(emu):
    rows = {row['trade_key']: row for row in trading.listings(emu, payload())}
    assert len(rows) == 9
    assert rows['k3']['shiny'] and rows['k4']['perfect_dvs']
    assert rows['k5']['setting'] == 'keep' and rows['k5']['editable']
    assert rows['k8']['setting'] == 'first' and rows['k1']['setting'] == 'auto'
    assert not rows['k7']['editable']
    assert rows['p1']['box'] == 0 and rows['p1']['editable']
    assert not {'listed', 'locked', 'reason', 'can_offer', 'source'} & set().union(*rows.values())
    assert [row['trade_key'] for row in trading.offers(emu, payload())] == ['k1', 'k8']


@pytest.mark.parametrize('wins, raised, goes', [(0, None, True), (1, None, False), (None, None, False), (0, 'k6', False)])
def test_a_trained_double_is_offered_unless_it_won_the_league_or_is_raised_next(emu, monkeypatch, wins, raised, goes):
    from pokesim.gen2 import league
    from pokesim.trade import worth
    rows = payload()
    monkeypatch.setattr(worth, 'given', lambda rated: frozenset({(1, 1)}))
    monkeypatch.setattr(worth, 'trained_doubles', lambda rated: frozenset({(1, 6)}))
    monkeypatch.setattr(trading, 'answers', lambda mon, key: mon['trade_key'] == key)
    monkeypatch.setattr(league, 'apply', lambda seen, store, data: {
        'storage': {'pokemon': [{**mon, 'elite_four_wins': wins} for mon in seen['storage']['pokemon']]}})
    emu.policy.pc_rated = lambda snapshot: []
    emu.store = SimpleNamespace(jobs=SimpleNamespace(now=SimpleNamespace(job=None), ranked=[SimpleNamespace(key=raised)]))
    rows['storage']['pokemon'].append(boxed(6, 9))
    offered = {row['trade_key']: row['trained'] for row in trading.offers(emu, rows)}
    assert offered.get('k6') is (True if goes else None)
    assert not offered['k1']


def test_a_shiny_is_offered_only_as_an_extra_one_nobody_locked(emu, monkeypatch):
    from pokesim.gen2 import league
    from pokesim.trade import worth
    rows = payload()
    rows['storage']['pokemon'] += [boxed(3, 9, shiny=True, trade_preference='locked'), boxed(3, 10, shiny=True)]
    monkeypatch.setattr(trading, 'room_for', lambda *args: lambda key: True)
    emu.snapshot.stored += tuple(SimpleNamespace(box=0, position=place, held_item=0) for place in (8, 9))
    for name in ('given', 'trained_doubles', 'covered_offers'):
        monkeypatch.setattr(worth, name, lambda rated: frozenset())
    monkeypatch.setattr(worth, 'extra_shinies', lambda rated: frozenset({(1, 3), (1, 9)}))
    monkeypatch.setattr(league, 'apply', lambda seen, store, data: {
        'storage': {'pokemon': [{**mon, 'elite_four_wins': 0} for mon in seen['storage']['pokemon']]}})
    emu.policy.pc_rated, emu.store = lambda snapshot: [], SimpleNamespace()
    offered = {row['trade_key']: (row['covered'], row['extra_shiny']) for row in trading.offers(emu, rows)}
    assert offered['k3'] == (True, True) and not {'k9', 'k10'} & offered.keys()


def test_an_arrival_is_offered_only_as_a_present(emu, monkeypatch):
    from pokesim.gen2 import presents
    from pokesim.trade import worth
    rows, found = payload(), {}
    rows['storage']['pokemon'] += [boxed(9, 6, trade_preference='friend'), boxed(9, 7, trade_preference='locked')]
    monkeypatch.setattr(worth, 'given', lambda rated: frozenset())
    monkeypatch.setattr(worth, 'trained_doubles', lambda rated: frozenset())
    monkeypatch.setattr(presents, 'offered', lambda policy, rated: found)
    emu.policy.pc_rated = lambda snapshot: []
    assert not {'k6', 'k7'} & {row['trade_key'] for row in trading.offers(emu, rows)}
    # A lock wins over everything else.
    found.update({(1, 6): 2, (1, 7): 1})
    offered = {row['trade_key']: row['present'] for row in trading.offers(emu, rows)}
    assert offered.get('k6') == 2 and 'k7' not in offered


@pytest.mark.parametrize('strangers, others, free, spares, known, fits', [
    (0, 6, 0, 0, 0, True), (1, 5, 1, 0, 0, True), (2, 4, 1, 0, 0, False), (2, 4, 2, 0, 0, True), (2, 4, 1, 1, 0, True),
    # Each boxed Pokémon the Time Capsule accepts can change places with a member it refuses, once one place is free.
    (2, 4, 1, 0, 1, True), (6, 0, 1, 0, 3, False), (6, 0, 1, 0, 4, True), (6, 0, 0, 1, 4, True), (2, 4, 0, 0, 9, False),
    # A free party slot does as well.
    (2, 3, 0, 0, 1, False), (2, 3, 0, 0, 2, True)])
def test_the_time_capsule_needs_a_way_for_every_member_it_refuses(monkeypatch, strangers, others, free, spares, known, fits):
    monkeypatch.setattr(trading, 'compatible', lambda member, data: member)
    monkeypatch.setattr(trading, 'may_go', lambda row: row.entry.slot != (0, 9))
    snapshot = SimpleNamespace(party=(False,) * strangers + (True,) * others, box_counts=(20,) * 13 + (20 - free,),
                               stored=(True,) * known + (False,) * 9)
    rated = [SimpleNamespace(entry=SimpleNamespace(slot=slot)) for slot in [*((0, place) for place in range(spares)), (0, 9)]]
    room = trading.capsule_room(snapshot, None, rated)
    assert room((0, 9)) is fits
    # The one that is traded makes no place.
    assert room((0, 0)) is (fits and not spares)


@pytest.mark.parametrize('pause', ['snapshot', 'league', 'contest'])
def test_paused_trading_still_lists_everyone_with_their_setting(emu, pause):
    if pause == 'snapshot':
        emu.snapshot = None
    elif pause == 'league':
        emu.policy.in_league = lambda snapshot: True
    else:
        emu.policy.collection['contest'] = True
    assert trading.offers(emu, payload()) == []
    rows = trading.listings(emu, payload())
    assert len(rows) == 9 and all(row['setting'] for row in rows)


def test_manual_inventory_offers_everyone_and_explains_time_capsule_limits(tmp_path, monkeypatch):
    from pokesim.store import Store

    party = (SimpleNamespace(species=9, egg=False, moves=(33,), held_item=0),
             SimpleNamespace(species=175, egg=False, moves=(33,), held_item=0))
    stored = (SimpleNamespace(species=1, egg=False, moves=(33, 200), held_item=0, box=0, position=0),
              SimpleNamespace(species=2, egg=False, moves=(33,), held_item=9, box=0, position=1),
              SimpleNamespace(species=3, egg=True, moves=(), held_item=0, box=0, position=2))
    snapshot = SimpleNamespace(party=party, stored=stored, items=())
    monkeypatch.setattr(trading, 'live_status', lambda *args: {
        'party': [{'species': 9, 'dex': 9, 'slot': 1, 'trainer_id': 1, 'dvs': (1,) * 5},
                  {'species': 175, 'dex': 175, 'slot': 2, 'trainer_id': 2, 'dvs': (2,) * 5}],
        'storage': {'pokemon': [boxed(1, 1, dex=1, trainer_id=3), boxed(2, 2, dex=2, trainer_id=4), boxed(3, 3, dex=3, egg=True, trainer_id=5)]}})
    monkeypatch.setattr(trading, 'unlocked', lambda *args: True)
    monkeypatch.setattr(trading, 'Memory', lambda *args: None)
    monkeypatch.setattr(trading, 'compatible', lambda mon, data: mon.species <= 151 and max(mon.moves) <= 165 and not mon.held_item)
    data = SimpleNamespace(item_names={9: 'FLOWER MAIL'})
    league = {'value': True}
    policy = SimpleNamespace(collection={}, in_league=lambda snap: league['value'])
    store = Store(tmp_path)
    try:
        emu = SimpleNamespace(snapshot=snapshot, policy=policy, data=data, paused=False, manual_mode=False,
                              pb=SimpleNamespace(memory=b''), status=lambda: {'game': {}})
        owner = trading.Participant(SimpleNamespace(store=store, emulator=emu),
                                    SimpleNamespace(adventure_id='gold', generation=2))
        inventory = owner.manual_inventory()
        assert inventory['reason'] == ''    # The League only delays a chosen trade.
        assert inventory['time_capsule_ready'] is True
        assert inventory['cartridge_generation'] == 2
        assert all(row['trade_key'] for row in inventory['pokemon'])
        names = {('party', 1): 'p1', ('party', 2): 'p2', ('box', 1): 'k1', ('box', 2): 'k2', ('box', 3): 'k3'}
        rows = {names[row['location'], row['slot']]: row for row in inventory['pokemon']}
        assert len(rows) == 5
        assert rows['p1']['blocked'] == '' and rows['p1']['time_capsule_compatible'] is True
        assert rows['p2']['time_capsule_reason'] == 'Red, Blue and Yellow only know the first 151 species'
        assert 'move that does not exist' in rows['k1']['time_capsule_reason']
        assert rows['k2']['blocked'] == ''
        assert 'Mail' in rows['k2']['time_capsule_reason']
        assert rows['k3']['blocked'] == 'Eggs cannot be traded'
        league['value'] = False
        policy.collection['contest'] = True
        assert owner.manual_inventory()['reason'] == 'Trading pauses during the current event'
    finally:
        store.close()


def test_a_full_party_and_full_pc_offer_nothing_and_block_boxed_manual_picks(emu):
    """Preparation deposits a party member before it withdraws the offer, so it needs one free slot."""
    emu.snapshot.party = tuple(SimpleNamespace(species=9) for _ in range(6))
    emu.snapshot.box_counts = (20,) * 13 + (19,)
    assert [row['trade_key'] for row in trading.offers(emu, payload())] == ['k1', 'k8']
    emu.snapshot.box_counts = (20,) * 14
    assert trading.sealed(emu.snapshot)
    assert trading.offers(emu, payload()) == []
    emu.snapshot.party = emu.snapshot.party[:5]
    assert not trading.sealed(emu.snapshot)
    assert [row['trade_key'] for row in trading.offers(emu, payload())] == ['k1', 'k8']


def test_a_sealed_pc_blocks_boxed_manual_picks_but_not_the_party(tmp_path, monkeypatch):
    from pokesim.store import Store
    party = tuple(SimpleNamespace(species=9, egg=False, moves=(33,), held_item=0) for _ in range(6))
    stored = (SimpleNamespace(species=1, egg=False, moves=(33,), held_item=0, box=0, position=0),)
    snapshot = SimpleNamespace(party=party, stored=stored, items=(), box_counts=(20,) * 14)
    monkeypatch.setattr(trading, 'live_status', lambda *args: {
        'party': [{'species': 9, 'dex': 9, 'slot': slot, 'trainer_id': slot, 'dvs': (slot,) * 5} for slot in range(1, 7)],
        'storage': {'pokemon': [boxed(1, 1, dex=1, trainer_id=9)]}})
    monkeypatch.setattr(trading, 'unlocked', lambda *args: False)
    monkeypatch.setattr(trading, 'Memory', lambda *args: None)
    monkeypatch.setattr(trading, 'compatible', lambda *args: True)
    store = Store(tmp_path)
    try:
        emu = SimpleNamespace(snapshot=snapshot, policy=SimpleNamespace(collection={}, in_league=lambda snap: False),
                              data=SimpleNamespace(item_names={}), paused=False, manual_mode=False,
                              pb=SimpleNamespace(memory=b''), status=lambda: {'game': {}})
        owner = trading.Participant(SimpleNamespace(store=store, emulator=emu),
                                    SimpleNamespace(adventure_id='gold', generation=2))
        rows = owner.manual_inventory()['pokemon']
        assert [row['blocked'] for row in rows if row['location'] == 'box'] == [trading.SEALED]
        assert all(row['blocked'] == '' for row in rows if row['location'] == 'party')
    finally:
        store.close()


def playing(emu):
    """Give the stub ``emu`` a running game thread that serves EmulatorBase.call."""
    import queue
    import threading
    from types import MethodType
    from pokesim.runtime.emulator import EmulatorBase
    emu.commands = queue.Queue()

    def serve():
        while (command := emu.commands.get()) is not None:
            function, done, response = command[1]
            try:
                response['result'] = function()
            except Exception as error:
                response['error'] = error
            finally:
                done.set()
    emu.thread = threading.Thread(target=serve, name='gen2-emulator', daemon=True)
    emu.call = MethodType(EmulatorBase.call, emu)
    return emu


def borrowing(emu, payload):
    """pyboy lends the cartridge's memory to one thread at a time, and the game thread holds it while it plays."""
    import threading
    if emu.thread.is_alive() and threading.current_thread() is not emu.thread:
        raise RuntimeError('Already mutably borrowed')
    return []


def test_the_trading_page_reads_the_offers_on_the_game_thread(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from pokesim.store import Store
    from pokesim.web.app import create_app
    from tests.test_visual_pass_fixes import gen2_emulator
    monkeypatch.setattr(trading, 'listings', borrowing)
    store = Store(tmp_path)
    emu = playing(gen2_emulator())
    emu.store = store
    emu.thread.start()
    try:
        response = TestClient(create_app(emu, store), raise_server_exceptions=False).get('/api/trading')
        assert response.status_code == 200, response.text
        assert response.json()['offers'] == []
    finally:
        emu.commands.put(None)
        store.close()


def test_a_stopped_game_reads_its_offers_on_the_request_and_a_busy_one_asks_for_a_retry(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from pokesim.store import Store
    from pokesim.web.app import create_app
    from tests.test_visual_pass_fixes import gen2_emulator
    monkeypatch.setattr(trading, 'listings', borrowing)
    store = Store(tmp_path)
    try:
        # No game thread runs, so none holds the memory.
        emu = playing(gen2_emulator())
        emu.store = store
        assert TestClient(create_app(emu, store)).get('/api/trading').json()['offers'] == []

        def busy(function, timeout=30):
            raise TimeoutError('The operation is still pending. Retry the same operation ID.')
        emu.thread = SimpleNamespace(is_alive=lambda: True)
        emu.call = busy
        response = TestClient(create_app(emu, store)).get('/api/trading')
        assert response.status_code == 503 and 'Try again' in response.json()['detail']
    finally:
        store.close()
