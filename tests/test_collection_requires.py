import itertools
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pokesim.planning.conditions import Can, Count, feasible
from pokesim.policies.collection import HUNT_BALLS, REPEATABLE, CollectionWorld, source_requires
from pokesim.policies.ledger import ledger
from pokesim.planning.ledger import MONEY
from pokesim.strategy_data import ITEMS
from test_events import snap
from test_strategy import mon

BOX = 20


def former_candidate(s, source, owned, can_surf):
    """The same checks written by hand, to compare with the declared requirements."""
    bag = dict(s.items)
    mode = source['method']
    # The Master Ball is kept for a legendary, and the Safari Zone gives its own balls.
    legendary = source.get('fragment') in ('ARTICUNO', 'ZAPDOS', 'MOLTRES', 'MEWTWO')
    balls = ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL') + (('MASTER_BALL',) if mode == 'safari' or legendary else ())
    if mode in ('grass', 'surf', 'fish', 'safari', 'static') and (
            not s.can_catch or not any(bag.get(ITEMS[n]) for n in balls)):
        return False
    if mode == 'surf' and not can_surf:
        return False
    if mode == 'fish' and not bag.get(ITEMS[source['rod']]):
        return False
    if mode == 'safari' and s.money < 800:
        return False
    if mode in ('gift', 'fossil') and len(s.party) >= 6 and not (len(s.party) < 6 or not s.box_full
                                                                 or s.next_free_box is not None):
        return False
    if mode in REPEATABLE and owned:
        normal = sum(bag.get(ITEMS[n], 0) for n in ('POKE_BALL', 'GREAT_BALL', 'ULTRA_BALL'))
        if mode != 'safari' and normal < 5:
            return False
    return True


def candidate(s, source, owned, can_surf):
    books = ledger()
    books.snapshot(s, kinds=(MONEY,))
    return bool(feasible(source_requires(source, owned), CollectionWorld(s, SimpleNamespace(can_surf=can_surf)),
                         books, key='collection'))


def test_sources_are_candidates_exactly_when_the_former_checks_passed():
    sources = [dict(method=mode, rod='GOOD_ROD') for mode in ('grass', 'surf', 'fish', 'safari', 'static', 'gift',
                                                             'fossil', 'trade', 'evolve')]
    sources += [dict(method='static', fragment=name) for name in ('MEWTWO', 'SNORLAX')]
    bags = [(), ((ITEMS['MASTER_BALL'], 1),), ((ITEMS['POKE_BALL'], 4),), ((ITEMS['POKE_BALL'], 3), (ITEMS['ULTRA_BALL'], 2)),
            ((ITEMS['GREAT_BALL'], 0), (ITEMS['GOOD_ROD'], 1)), ((ITEMS['GREAT_BALL'], 9), (ITEMS['OLD_ROD'], 1))]
    rooms = [dict(party=(mon(),)),
             dict(party=(mon(),) * 6),
             dict(party=(mon(),) * 6, boxed_pokemon=((1, 5),) * BOX, box_counts=(BOX, 3)),
             dict(party=(mon(),) * 6, boxed_pokemon=((1, 5),) * BOX, box_counts=(BOX,) * 12)]
    for source, items, room, money, owned, surf in itertools.product(sources, bags, rooms, (799, 800), (False, True),
                                                                     (False, True)):
        s = snap(items=items, money=money, **room)
        assert candidate(s, source, owned, surf) == former_candidate(s, source, owned, surf), (source, items, room, money)


@pytest.mark.parametrize('method', ['gift', 'fossil'])
def test_no_gift_takes_the_last_free_place(method):
    for free, offered in ((2, True), (1, False), (0, False)):
        s = snap(party=(mon(),) * 6, boxed_pokemon=((1, 5),) * (BOX - free), box_counts=(BOX - free,) + (BOX,) * 11)
        assert candidate(s, dict(method=method), False, False) == offered, free


def test_the_bots_shiny_hunt_runs_at_the_last_place_only_when_something_could_go_after_it():
    from pokesim import pcvalue
    from pokesim.policies.collection import catch_room
    s = snap(party=(mon(),) * 6, box_counts=(BOX - 1,) + (BOX,) * 11, items=((ITEMS['POKE_BALL'], 9),))
    one, none, two = (catch_room(replace(s, box_counts=(BOX - free,) + (BOX,) * 11)) for free in (1, 0, 2))
    only = pcvalue.Entry((0, 1), (16, 0), 'Pidgey', 5, dvs=(8,) * 5)
    arrival = pcvalue.Entry((0, 2), (16, 0), 'Pidgey', 5, dvs=(1,) * 5, friend=1)
    # Once the shiny is in, no place is left, and then the oldest arrival from a linked game may go.
    for rows, stays_shut in (([only], True), ([only, arrival], False)):
        rated = lambda rows=rows: pcvalue.rate(rows)  # noqa: E731
        assert pcvalue.full(one, rated) and pcvalue.shiny_full(one, rated) is stays_shut
        assert pcvalue.shiny_full(none, rated) and not pcvalue.shiny_full(two, rated)


def test_a_hunt_waits_at_the_last_place_until_something_may_go():
    from pokesim import pcvalue
    from pokesim.pcvalue import full
    from pokesim.policies.collection import catch_room
    only = pcvalue.Entry((0, 1), (16, 0), 'Pidgey', 5, dvs=(8,) * 5)
    spare = pcvalue.Entry((0, 2), (16, 0), 'Pidgey', 5, dvs=(1,) * 5)
    s = snap(party=(mon(),) * 6, box_counts=(BOX - 1,) + (BOX,) * 11, items=((ITEMS['POKE_BALL'], 9),))
    one, none, two = (catch_room(replace(s, box_counts=(BOX - free,) + (BOX,) * 11)) for free in (1, 0, 2))
    assert full(one, lambda: pcvalue.rate([only])) and not full(one, lambda: pcvalue.rate([only, spare]))
    assert not full(two, lambda: pcvalue.rate([only]))
    # The last place is a missing entry's, and with none even that waits.
    assert not full(one, lambda: pcvalue.rate([only]), takes_last=True)
    assert full(none, lambda: pcvalue.rate([only]), takes_last=True)
    for no_place in (True, False):
        answer = feasible(source_requires(dict(method='grass'), True), CollectionWorld(s, None, no_place))
        assert bool(answer) is not no_place


def test_a_missing_condition_is_named_in_the_answer():
    s = snap(items=((ITEMS['POKE_BALL'], 2),), money=500)
    answer = feasible(source_requires(dict(method='grass'), True), CollectionWorld(s, SimpleNamespace(can_surf=False)))
    assert answer.missing == (HUNT_BALLS,)
    books = ledger()
    books.snapshot(s, kinds=(MONEY,))
    safari = feasible(source_requires(dict(method='safari'), False), CollectionWorld(s, None), books, key='collection')
    assert not safari.missing and safari.shortfall.missing == {MONEY: 300}
    full = snap(party=(mon(),) * 6, boxed_pokemon=((1, 5),) * BOX, items=((ITEMS['POKE_BALL'], 9),))
    answer = feasible(source_requires(dict(method='static'), False), CollectionWorld(full, None))
    assert answer.missing == (Can('catch'),)
    assert Count((ITEMS['POKE_BALL'], ITEMS['ULTRA_BALL']), 5).holds(CollectionWorld(snap(
        items=((ITEMS['POKE_BALL'], 3), (ITEMS['ULTRA_BALL'], 2))), None))
