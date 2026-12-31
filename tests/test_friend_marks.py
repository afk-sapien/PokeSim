"""A game keeps its newest arrivals from linked adventures: no release and no trade takes them."""
from collections import Counter
from dataclasses import replace

import pytest

from pokesim.pcvalue import FROM_FRIEND, Entry, Inputs, deadlocked, gives, may_go, queue, rate, releases, remember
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
    assert store.trade_preferences()['key-2'] == {'state': FRIEND, 'place': 10}
    assert store.trade_preferences()['key-3'] == {'state': FRIEND, 'place': 1}


def test_an_arrival_that_travels_on_leaves_its_place_to_the_others(store):
    with store.transaction() as db:
        for key in ('one~x', 'two~x', 'two~y'):
            friends.add(db, key)
        # The trade names a copy with no twin by its family key alone.
        friends.add(db, 'three~x', sent='one')
        friends.add(db, 'four~x', sent='two~y')
        friends.add(db, 'four~x', sent='two~y')
    assert friends.read(store.db) == ('two~x', 'three~x', 'four~x')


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
    assert [row.entry for row in queue(rows)] == [spare]
    assert rows[2].reason == FROM_FRIEND and gives(rows[1]) and not gives(rows[2])
    # An owner's release request still goes first.
    asked = pidgey(2, friend=True, requested='release')
    assert [row.entry for row in queue(rate([best, spare, asked]))] == [asked, spare]


def test_a_visit_takes_no_newest_arrival_however_many_it_asks_for():
    away = replace(pidgey(1, (0, 3, 3, 3, 3)), slot=(1, 1))
    needed = replace(pidgey(1, (0, 2, 2, 2, 2), role=True), slot=(2, 1))
    friend, asked = pidgey(3, friend=True), replace(pidgey(9, (0, 4, 4, 4, 4), requested='release'), slot=(3, 9))
    for inputs in (Inputs(), Inputs(no_place=True)):
        rows = rate([pidgey(0, (15, 14, 14, 14, 14)), friend, needed, away, asked], inputs)
        kept = [row.entry for row in rows if row.status == 'kept']
        assert [row.entry for row in releases(rows, 4, active_box=0)] == [asked, away, *kept]


@pytest.mark.parametrize('best, goes', [({}, True), ({'level': 19}, False), ({'dvs': (0, 1, 1, 1, 1)}, True),
                                        ({'locked': True}, False)])
def test_an_older_copy_from_a_trade_goes_only_while_one_as_high_and_as_rare_stays(best, goes):
    top = replace(pidgey(0, (15, 14, 14, 14, 14)), **best)
    came = pidgey(1, linked=True)
    row = rate([top, came])[1]
    assert (row.entry in [found.entry for found in queue(rate([top, came]))]) is goes
    # One of the game's own goes as before, and an arrival from a linked adventure can still be traded on.
    assert may_go(rate([top, pidgey(1)])[1]) or 'locked' in best
    assert gives(row)


@pytest.mark.parametrize('best', [{}, {'level': 19}, {'locked': True}])
def test_a_newest_arrival_is_the_last_resort_whether_one_covers_it_or_not(best):
    top = replace(pidgey(0, (15, 14, 14, 14, 14)), **best)
    old, new, shiny = pidgey(1, friend=3), pidgey(2, (0, 1, 1, 1, 0), friend=9), pidgey(3, (10,) * 5, friend=1)
    assert not queue(rate([top, new, old, shiny]))
    gone, left = [], [top, new, old, shiny]
    while (going := queue(rate(left, Inputs(no_place=True)))):
        row, = going
        assert row.describe().startswith('Goes only when nothing else can.') and not gives(row)
        gone.append(row.entry)
        left.remove(row.entry)
        # One place is enough, so the next one stays until it is gone again.
        assert not queue(rate(left))
    assert gone == [old, new]


def test_an_arrival_that_a_copy_that_stays_covers_goes_before_an_uncovered_one():
    best = pidgey(0, (15, 14, 14, 14, 14))
    high, first, second, higher = (replace(pidgey(place, (0, 1, 1, 1, place)), friend=age, level=level)
                                   for place, age, level in ((1, 1, 30), (2, 2, 20), (3, 5, 20), (4, 6, 31)))
    gone, left = [], [best, higher, second, first, high]
    while (going := queue(rate(left, Inputs(no_place=True)))):
        gone += [row.entry for row in going]
        left.remove(gone[-1])
    # The higher one covers the others only until it goes itself, so it does not count.
    assert gone == [first, second, high, higher]


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('dvs', [(10,) * 5, (15,) * 5])
def test_a_shiny_or_perfect_arrival_stays_beside_one_that_covers_it_while_it_is_one_of_the_ten(generation, dvs):
    from types import SimpleNamespace
    from pokesim.gen2.release import rated as gen2_rated
    from pokesim.policies.team import release_rated

    def going(marked):
        settings = friends.marked({}, (identity({'trainer_id': 13132, 'dvs': dvs, 'dex': 16}),) if marked else ())
        full = {'box_counts': (20,) * 12}
        if generation == 1:
            s = snapshot([stored(0, dvs=dvs, level=100), stored(1, dvs=dvs, trainer_id=13132)], **full)
            rows = release_rated(s, partners=frozenset({13132}), preferences=settings)
        else:
            mons = tuple(SimpleNamespace(species=16, trainer_id=trainer, dvs=dvs, level=level, experience=8000, caught=0,
                                         stat_exp=(0,) * 5, egg=False, box=0, position=place)
                         for place, (trainer, level) in enumerate(((4321, 100), (13132, 20))))
            rows = gen2_rated(SimpleNamespace(party=(), stored=mons, **full), preferences=settings,
                              owners=frozenset({4321, 13132}), player=4321)
        rows = rate([row.entry for row in rows], replace(rows.inputs, no_place=True))
        return [row.entry.slot for row in queue(rows)]
    assert going(marked=False) == [(0, 1)] and going(marked=True) == []


def test_the_plain_copy_beside_a_shiny_goes_before_an_arrival_and_an_arrival_leaves_no_easier_bar():
    shiny, plain = replace(pidgey(0, (10,) * 5), level=100), pidgey(1, (0, 9, 9, 9, 9))
    friend = Entry((0, 2), (19, 0), 'Rattata', 20, dvs=(0, 1, 1, 1, 1), friend=1)
    best = Entry((0, 3), (19, 0), 'Rattata', 20, dvs=(15, 14, 14, 14, 14))
    rated = rate([shiny, plain, friend, best], Inputs(no_place=True))
    assert [row.entry for row in queue(rated)] == [plain]
    left = rate([shiny, friend, best], Inputs(no_place=True), rated)
    row, = queue(left)
    assert row.entry == friend and remember({}, row) == {'19:0': row.rarity}
    assert list(left) == list(rate([shiny, friend, best], Inputs(no_place=True)))


def test_the_last_resort_takes_no_copy_from_a_trade():
    shiny = replace(pidgey(0, (10,) * 5), level=100)
    assert [may_go(row) for row in rate([shiny, pidgey(1)])] == [False, True]
    assert not any(map(may_go, rate([shiny, pidgey(1, linked=True)])))


def test_a_mark_names_the_twin_that_arrived():
    first, second = (stored(place, dvs=(0, 6, 6, 6, 6), nick=nick) for place, nick in ((1, 'ANNA'), (2, 'BERT')))
    rows = snapshot(best_and(first, second)).storage_entries()
    twins = {mon['nick']: mon for mon in rows if mon['nick'] in ('ANNA', 'BERT')}
    listed = lambda settings, mons=rows: {  # noqa: E731
        mon['nick']: mon['trade_preference'] for mon in apply({'party': [], 'storage': {'pokemon': mons}}, settings)['storage']['pokemon']}
    mark = friends.name(twins['BERT'])
    settings = friends.marked({}, (mark,))
    assert (listed(settings)['ANNA'], listed(settings)['BERT']) == ('auto', FRIEND)
    # The mark stays with it once its twin is gone, and the release policy, which cannot tell twins apart, keeps both.
    assert listed(settings, [twins['BERT']])['BERT'] == FRIEND
    root = identity(twins['BERT'])
    assert merged(settings)[root]['state'] == FRIEND and mark != friends.name(twins['ANNA'])
    # The owner's setting on it is stored under the family key while it has no twin.
    own = {root: {'state': KEEP, 'nick': 'BERT', 'name': 'Pidgey', 'dex': 16}}
    assert friends.marked(own, (mark,)) == own
    other = {root: {'state': 'offered', 'nick': 'ANNA', 'name': 'Pidgey', 'dex': 16}}
    assert friends.marked(other, (mark,))[mark] == {'state': FRIEND, 'place': 1}


def test_an_egg_does_not_stand_in_for_the_only_hatched_copy(monkeypatch):
    from types import SimpleNamespace
    from pokesim.gen2 import trading
    from test_gen2_trade_listings import boxed
    for name, value in (('available_trade_item', 0), ('compatible', True), ('evolved_species', None), ('_stock', set())):
        monkeypatch.setattr(trading, name, lambda *args, value=value, **kwargs: value)
    snap = SimpleNamespace(items=(), stored=tuple(SimpleNamespace(box=0, position=place, held_item=0) for place in range(3)))
    emu = SimpleNamespace(snapshot=snap, data=None, policy=SimpleNamespace(collection={}, in_league=lambda snapshot: False))
    row, = trading.offers(emu, {'party': [], 'storage': {'pokemon': [
        boxed(1, 1, trade_preference='offered'), boxed(1, 2, egg=True)]}})
    assert row['last_copy']


def test_full_boxes_with_ten_marked_copies_still_make_one_place_at_a_time():
    only = [Entry((box, place), (1 + 20 * box + place, 0), '?', 20, dvs=(8,) * 5) for box in range(7) for place in range(20)
            if 1 + 20 * box + place != 16]
    marked = [pidgey(place + 100, friend=10 - place) for place in range(10)]
    held = [pidgey(99, (15, 14, 14, 14, 14)), *only, *marked]
    rows = rate(held, Inputs(no_place=True))
    assert not deadlocked(rows, 0) and [row.entry for row in queue(rows)] == [marked[-1]]
    # With a place left no hunt can count on them.
    assert not any(map(may_go, rate(held)))


def test_gen1_release_and_listing_read_the_mark():
    own, friend = stored(1, dvs=(0, 6, 6, 6, 6)), stored(2, dvs=(0, 2, 2, 2, 2), trainer_id=13132)
    s = snapshot(best_and(own, friend))
    key = identity(next(mon for mon in s.storage_entries() if mon['trainer_id'] == 13132))
    settings = friends.marked({}, (key,))
    assert order(s, partners=frozenset({13132})) == [(0, 2), (0, 1)]
    assert order(s, partners=frozenset({13132}), preferences=settings) == [(0, 1)]
    listed = apply({'party': [], 'storage': {'pokemon': s.storage_entries()}}, settings)['storage']['pokemon']
    marks = Counter(mon['trade_preference'] for mon in listed)
    assert marks[FRIEND] == 1 and {mon['trade_setting'] for mon in listed} == {'auto'}
    assert protected(FRIEND, (0, 2, 2, 2, 2)) and merged(settings)[key]['state'] == FRIEND


def test_both_generations_know_a_copy_from_a_linked_trainer():
    from types import SimpleNamespace
    from pokesim.gen2.release import entries as gen2_entries
    from pokesim.policies.team import entries as gen1_entries
    s = snapshot(best_and(*(stored(place, dvs=(0, place, 2, 2, 2), trainer_id=trainer)
                            for place, trainer in ((1, 13132), (2, 20897)))))
    # The player's own trainer can be on the list, when a copy came home.
    linked = frozenset({13132, s.player_id})
    assert {row.record['trainer_id'] for row in gen1_entries(s, partners=linked) if row.linked} == {13132}
    mons = tuple(SimpleNamespace(species=16, trainer_id=trainer, dvs=(0, 2, 2, 2, 2), level=20, experience=8000,
                                 stat_exp=(0,) * 5, egg=False, box=0, position=place, caught=0)
                 for place, trainer in enumerate((4321, 13132, 20897)))
    view = SimpleNamespace(party=(), stored=mons)
    rows = gen2_entries(view, {}, owners=frozenset({4321, 13132}), player=4321)
    assert [row.linked for row in rows] == [False, True, False]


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
    assert row.friend == 1 and not row.locked
    policy = SimpleNamespace(trade_preferences=lambda: settings, collection={}, requests=None)
    assert set(settings) <= kept(policy)
