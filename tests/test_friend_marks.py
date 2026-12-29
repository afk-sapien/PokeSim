"""A game keeps its newest arrivals from linked adventures: no release and no trade takes them."""
from collections import Counter

import pytest

from pokesim.pcvalue import FROM_FRIEND, Entry, deadlocked, gives, queue, rate
from pokesim.runtime import participant
from pokesim.runtime.participant import recover_storage
from pokesim.store import Store
from pokesim.trade import friends
from pokesim.trade.preferences import FRIEND, KEEP, PREFIX, apply, identity, merged, protected
from test_managed_participant import committed
from test_release_origins import best_and, order, snapshot, stored


def arrival(store, key):
    record = committed(store)
    record['incoming_key'] = key
    store.set(participant.PREFIX + record['id'], record)
    return record


def pidgey(position, dvs=(0, 1, 1, 1, 1), **changes):
    return Entry((0, position), (16, 0), 'Pidgey', 20, dvs=dvs, **changes)


@pytest.fixture
def store(tmp_path):
    opened = Store(tmp_path)
    yield opened
    opened.close()


def test_the_newest_ten_arrivals_carry_the_mark(store):
    for number in range(12):
        with store.transaction() as db:
            friends.add(db, f'key-{number}')
    with store.transaction() as db:
        friends.add(db, 'key-2')
        friends.add(db, 'key-2')
        friends.add(db, None)
    assert friends.read(store.db) == tuple(f'key-{number}' for number in (3, 4, 5, 6, 7, 8, 9, 10, 11, 2))
    assert store.trade_preferences()['key-2'] == {'state': FRIEND}


def test_the_owners_own_setting_wins(store):
    with store.transaction() as db:
        friends.add(db, 'key')
    store.set(PREFIX + 'key', {'state': KEEP})
    assert store.trade_preferences()['key']['state'] == KEEP


def test_a_crash_before_the_commit_keeps_neither_and_recovery_keeps_both(store, monkeypatch):
    record = arrival(store, 'friend-key')

    def crash(*args, **kwargs):
        raise OSError('the disk went away')
    with monkeypatch.context() as patch:
        patch.setattr(participant.journal, 'add', crash)
        with pytest.raises(OSError):
            participant._promote(store, record)
    assert friends.read(store.db) == () and store.get('trade_barrier') is None
    recover_storage(store)
    recover_storage(store)
    assert friends.read(store.db) == ('friend-key',) and store.get('trade_barrier') == record['id']


def test_a_trade_an_older_version_staged_still_commits(store):
    participant._promote(store, committed(store))
    assert friends.read(store.db) == ()


def test_a_marked_copy_goes_after_every_other_and_is_not_given(store):
    best, spare, friend = pidgey(0, (15, 14, 14, 14, 14)), pidgey(1, (0, 3, 3, 3, 3)), pidgey(2, friend=True)
    rows = rate([best, spare, friend])
    assert [row.entry for row in queue(rows)] == [spare, friend]
    assert rows[2].reason == FROM_FRIEND and gives(rows[1]) and not gives(rows[2])
    # An owner's release request still goes first.
    asked = pidgey(2, friend=True, requested='release')
    assert [row.entry for row in queue(rate([best, spare, asked]))] == [asked, spare]


def test_full_boxes_with_ten_marked_copies_still_make_room():
    only = [Entry((box, place), (1 + 20 * box + place, 0), '?', 20, dvs=(8,) * 5) for box in range(7) for place in range(20)
            if 1 + 20 * box + place != 16]
    marked = [pidgey(place + 100, friend=True) for place in range(10)]
    rows = rate([pidgey(99, (15, 14, 14, 14, 14)), *only, *marked])
    assert not deadlocked(rows, 0) and {row.entry for row in queue(rows)} == set(marked)


def test_gen1_release_and_listing_read_the_mark():
    own, friend = stored(1, dvs=(0, 6, 6, 6, 6)), stored(2, dvs=(0, 2, 2, 2, 2), trainer_id=13132)
    s = snapshot(best_and(own, friend))
    key = identity(next(mon for mon in s.storage_entries() if mon['trainer_id'] == 13132))
    settings = friends.marked({}, (key,))
    assert order(s, partners=frozenset({13132})) == [(0, 2), (0, 1)]
    assert order(s, partners=frozenset({13132}), preferences=settings) == [(0, 1), (0, 2)]
    listed = apply({'party': [], 'storage': {'pokemon': s.storage_entries()}}, settings)['storage']['pokemon']
    marks = Counter(mon['trade_preference'] for mon in listed)
    assert marks[FRIEND] == 1 and {mon['trade_setting'] for mon in listed} == {'auto'}
    assert protected(FRIEND, (0, 2, 2, 2, 2)) and merged(settings)[key]['state'] == FRIEND


def test_gen1_never_offers_a_marked_copy_even_as_a_last_one():
    from pokesim.broker.inventory import normalise
    from pokesim.broker.routine import offers
    mon = {'species': 36, 'dex': 16, 'level': 20, 'box': 1, 'position': 1, 'dvs': [0, 2, 2, 2, 2], 'stat_exp': [0] * 5,
           'trade_key': 'k', 'name': 'Pidgey', 'nick': 'PIDGEY'}
    listed = lambda state, dvs=mon['dvs']: offers(normalise('a', '', {  # noqa: E731
        'started': True, 'party': [], 'storage': {'pokemon': [{**mon, 'dvs': dvs, 'trade_preference': state}]}},
        gives=frozenset({(1, 1)})), True)
    assert listed('auto') and not listed(FRIEND) and not listed(KEEP)
    # Shiny and perfect DVs.
    assert not listed('auto', [0, 2, 10, 10, 10]) and not listed('auto', [15] * 5)


def test_gen2_release_and_npc_trades_read_the_mark():
    from types import SimpleNamespace
    from pokesim.gen2.npc_trades import kept
    from pokesim.gen2.release import entries
    mon = SimpleNamespace(species=16, trainer_id=13132, dvs=(0, 2, 2, 2, 2), level=20, experience=8000, stat_exp=(0,) * 5,
                          egg=False, box=0, position=1, caught=0)
    settings = friends.marked({}, (identity({'trainer_id': 13132, 'dvs': mon.dvs, 'dex': 16}),))
    row, = entries(SimpleNamespace(party=(), stored=(mon,)), {}, settings)
    assert row.friend and not row.locked
    policy = SimpleNamespace(trade_preferences=lambda: settings, collection={}, requests=None)
    assert set(settings) <= kept(policy)
