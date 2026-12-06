"""A give is the whole of its goal, so the waste measure credits it (planning/progress.py events). The measure
moves, the play does not: only the replay reads these events. A give the game refuses stays dry, and a give
that hands back the item it just took still trips task_repeat."""
import os
from types import SimpleNamespace

import pytest

from pokesim.gen2.data import GameData
from pokesim.gen2.menus import Give, Take
from pokesim.invariants import LIMITS, MINUTE, Invariants
from pokesim.planning.progress import events
from pokesim.replay.rung import _goal_events


@pytest.fixture(scope='module', params=['gold', 'silver', 'crystal'])
def data(request):
    directory = os.environ.get('GEN2_DATA_DIR')
    if not directory:
        pytest.skip('Set GEN2_DATA_DIR to generated local game data')
    return GameData.load(directory, request.param)


def mon(species, held_item=0, **extra):
    return SimpleNamespace(**{'species': species, 'nick': str(species), 'trainer_id': 4321, 'dvs': (10, 10, 10, 10),
                              'level': 40, 'experience': 60000, 'moves': (33, 0, 0, 0), 'hp': 100, 'status': 0,
                              'pp': (35, 0, 0, 0), 'egg': False, 'held_item': held_item, **extra})


def snapshot(party, items):
    return SimpleNamespace(owned=frozenset({16, 157}), party=tuple(party), items=tuple(items), box_counts=(5,) * 14,
                           badges=0xFFFF, hall_of_fame_count=1, event_flags=b'\0\0', valid=True, in_battle=0)


def kinds(found):
    return [(event.kind, event.detail) for event in found]


@pytest.mark.parametrize('hand', ['empty', 'held'])
def test_an_accepted_give_is_credited_in_every_game(data, hand):
    # A Gold trainee held the share, so its give swapped and the bag gained the share back. A Silver or Crystal
    # trainee had an empty hand, so the same give, at the same cost, gained the bag nothing and read as wasted.
    egg, share, berry = data.items['LUCKY_EGG'], data.items['EXP_SHARE'], data.items['BERRY']
    had = share if hand == 'held' else 0
    before = snapshot([mon(157), mon(16, had)], [(berry, 3), (egg, 1)])
    after = snapshot([mon(157), mon(16, egg)], [(berry, 3)] + ([(share, 1)] if had else []))
    gained = (share, egg) if had else (egg,)
    assert kinds(events(before, after)) == [('item', gained)]
    assert kinds(_goal_events('collection_equip', before, after)) == [('item', gained)]


def test_a_refused_give_stays_dry(data):
    # The game refused the give, so no hand changed and the bag kept the egg. A guard: it passes on the tree
    # before this change too.
    egg, berry = data.items['LUCKY_EGG'], data.items['BERRY']
    before = snapshot([mon(157), mon(16)], [(berry, 3), (egg, 1)])
    refused = snapshot([mon(157), mon(16)], [(berry, 3), (egg, 1)])
    assert events(before, refused) == []
    assert _goal_events('collection_equip', before, refused) == []


def test_an_item_left_in_hand_or_a_new_partner_gains_nothing(data):
    # Only a slot that keeps its species and holds an item it did not hold before gains it. A guard: it passes
    # on the tree before this change too.
    egg = data.items['LUCKY_EGG']
    holding = snapshot([mon(157), mon(16, egg)], [])
    assert events(holding, holding) == []
    swapped = snapshot([mon(157), mon(19, egg)], [])
    assert events(snapshot([mon(157), mon(16)], []), swapped) == []


def test_each_pokemon_is_compared_with_itself_not_with_its_slot(data):
    # A deposit closed the party's gap, so a holder of the same species moved into the slot of an empty-handed
    # one. Compared by slot, that read as a give and as levels gained, and credited a trip whose give failed.
    egg = data.items['LUCKY_EGG']
    empty, holder = mon(16, dvs=(1, 2, 3, 4), level=30), mon(16, egg, dvs=(5, 6, 7, 8), level=45)
    before = snapshot([mon(157), empty, holder], [])
    after = snapshot([mon(157), holder], [])
    after.box_counts = (6,) + (5,) * 13
    assert events(before, after) == []
    # A give in the same window as a lead swap is still the give, and so is the level the trainee gained.
    trainee = mon(16, dvs=(1, 2, 3, 4), level=30)
    given = mon(16, egg, dvs=(1, 2, 3, 4), level=31)
    swapped = kinds(events(snapshot([mon(157), trainee], [(egg, 1)]), snapshot([given, mon(157)], [])))
    assert swapped == [('item', (egg,)), ('level', 1)]


def test_a_give_that_hands_back_the_item_it_just_took_still_trips_task_repeat(data):
    # Each give and each take of a ping-pong gains an item, the give in the hand and the take in the bag, so
    # the measure credits both (the give's credit is new). The invariant counts menu tasks started, whatever
    # they gain, so the loop still trips. The trip is a guard: it passes on the tree before this change too.
    egg = data.items['LUCKY_EGG']
    empty, holding = snapshot([mon(157), mon(16)], [(egg, 1)]), snapshot([mon(157), mon(16, egg)], [])
    assert kinds(events(empty, holding)) == [('item', (egg,))]
    assert kinds(events(holding, empty)) == [('item', (egg,))]
    counters = Invariants(2)
    policy = SimpleNamespace(menu=None, task_key=lambda menu: menu.key())
    limit, frame = LIMITS[2]['task_repeat'], MINUTE // 8
    # The first look only primes the counter, so the loop starts from a read with nothing in hand.
    tripped = counters.observe(policy, empty, 0)
    for _ in range(limit + 1):
        for task, read in ((Give(egg, 1), holding), (None, holding), (Take(1), empty), (None, empty)):
            policy.menu = task
            tripped += counters.observe(policy, read, frame)
            frame += MINUTE // 8
    assert frame < 60 * MINUTE
    assert tripped == ['task_repeat']
    assert counters.tripped['task_repeat'] == (f'the Give {egg} 1 menu task started {limit + 1} times in 60 game '
                                               f'minutes, more than {limit}')
