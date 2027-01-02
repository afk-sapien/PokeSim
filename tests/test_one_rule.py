"""The one rule for room in the PC (pcvalue.step): ten places stay free, and one Pokémon of each species stays."""
import random
from itertools import count

import pytest

from pokesim import pcvalue
from pokesim.pcvalue import (BEST, BESIDE, LETTER, PERFECT, UNOWN, WINNER, Entry, Inputs, farewell, full, gives, group, incoming,
                             keeper, may_go, may_use_up, queue, rate, visit, worth)
from pokesim.planning.ledger import ROOM, box_wanted

SHINY, PLAIN, GOOD = (10, 10, 10, 10, 10), (0, 0, 0, 0, 1), (15, 15, 15, 15, 14)
FLAWLESS = (15,) * 5
PLACES = count()


@pytest.fixture(autouse=True)
def first_box(monkeypatch):
    """Releases go box by box, so each test fills the boxes from the first place, whatever ran before it."""
    monkeypatch.setitem(globals(), 'PLACES', count())


def mon(dex=16, level=5, dvs=PLAIN, **more):
    place = next(PLACES)
    return Entry((place // 20, place % 20), group(dex, dvs), f'#{dex}', level, experience=level ** 3, dvs=dvs, **more)


def leaves(*mons, inputs=Inputs(), headroom=-1000):
    return [row.entry for row in visit(rate(list(mons), inputs), headroom)]


def keeps(new, *mons, headroom=ROOM, room=ROOM + 5, missing=False):
    found = worth(rate([*mons, incoming(new.dex, new.name, new.level, dvs=new.dvs)]), headroom=headroom, room=room, missing=missing)
    return found.keep


@pytest.mark.parametrize('free, wanted', [(0, 10), (9, 1), (10, 0), (30, 0)])
def test_a_visit_frees_what_lacks_to_ten_places(free, wanted):
    assert box_wanted(free) == wanted
    assert len(visit(rate([mon() for _ in range(40)]), free)) == wanted


def test_one_of_each_species_stays_and_the_rest_leaves_most_common_first():
    common, rarer, best, other = mon(), mon(dvs=(5, 9, 9, 9, 9)), mon(dvs=GOOD), mon(19)
    assert leaves(common, best, other, rarer) == [common, rarer]


def test_the_level_100_stays_before_a_rarer_one():
    raised, rare = mon(level=100), mon(level=60, dvs=GOOD)
    assert leaves(raised, rare) == [rare]


def test_a_second_level_100_is_as_ordinary_as_any_second():
    better, worse, low = mon(level=100, dvs=GOOD), mon(level=100), mon(dvs=(5, 9, 9, 9, 9))
    assert leaves(better, worse, low) == [worse, low]


def test_the_order_of_the_groups():
    """Seconds, then second shinies, second legendaries, Unown letters and last the plain level 100 beside its shiny."""
    second, first = mon(19), mon(19, dvs=GOOD)
    shiny, shiny_low, plain = mon(level=50, dvs=SHINY), mon(dvs=(2, 10, 10, 10, 10)), mon(level=100)
    legend, legend_low = mon(150, level=70), mon(150, level=70, dvs=(0, 0, 0, 0, 2))
    letter, letter_low = mon(UNOWN, dvs=GOOD), mon(UNOWN)
    assert letter.group != letter_low.group
    everything = [second, first, shiny, shiny_low, plain, legend, legend_low, letter, letter_low]
    gone = leaves(*random.Random(1).sample(everything, len(everything)))
    assert [gone[0], *gone[3:]] == [second, letter_low, plain]
    assert gone[1] == shiny_low and gone[2] in (legend, legend_low)


def test_a_shiny_at_level_100_is_the_level_100_of_its_species():
    raised, plain = mon(level=100, dvs=SHINY), mon(level=100, dvs=GOOD)
    assert leaves(raised, plain) == [plain]
    assert rate([raised, plain])[1].status == 'spare'


def test_a_plain_one_beside_a_shiny_that_still_trains_goes_last():
    plain = rate([mon(level=40, dvs=SHINY), mon(level=100)])[1]
    assert (plain.status, plain.reason) == ('kept', BESIDE) and may_go(plain) and not gives(plain)


def test_a_linked_game_never_gets_the_level_100_beside_its_shiny():
    raised, low = mon(level=100), mon(level=20)
    rated = rate([mon(level=40, dvs=SHINY), raised, low], Inputs(demand={16: 1}))
    assert rated[1].reason == BESIDE and not gives(rated[1])


@pytest.mark.parametrize('level', [20, 100])
@pytest.mark.parametrize('best', [{'level': 100, 'dvs': SHINY}, {'level': 40, 'dvs': SHINY}])
def test_the_best_perfect_one_stays_and_goes_last_of_all(level, best):
    kept, second, other = mon(level=level, dvs=FLAWLESS), mon(level=level - 10, dvs=FLAWLESS), mon(19)
    others = [mon(**best), other, mon(19, dvs=GOOD), mon(level=30), mon(dvs=(2, 10, 10, 10, 10)), mon(150), mon(150, dvs=GOOD)]
    rated = rate([kept, second, *others])
    gone = leaves(kept, second, *others)
    assert (rated[0].reason, rated[0].place()) == (PERFECT, 'Stays: perfect') and not gives(rated[0])
    assert gone[-1] == kept and others[0] not in gone
    shinies = [entry for entry in gone if entry.dvs == (2, 10, 10, 10, 10)]
    assert gone.index(other) < gone.index(shinies[0]) < gone.index(second) < gone.index(others[5])
    assert farewell(rated, rated[1]).endswith(f'a perfect one at Lv {level} stays')


@pytest.mark.parametrize('level, reasons', [(100, [BEST, '', '']), (20, [PERFECT, '', BEST])])
def test_a_perfect_one_without_a_shiny(level, reasons):
    """It is the one that stays, or it stays beside the one that trained further."""
    rated = rate([mon(level=level, dvs=FLAWLESS), mon(level=10, dvs=FLAWLESS), mon(level=60, dvs=GOOD)])
    assert [row.reason for row in rated] == reasons


def test_a_perfect_catch_is_kept_beside_the_shiny():
    assert keeps(mon(dvs=FLAWLESS), mon(level=100, dvs=SHINY))
    assert not keeps(mon(dvs=FLAWLESS), mon(level=100, dvs=SHINY), mon(level=100, dvs=FLAWLESS))


def test_a_perfect_one_takes_no_place_of_the_copy_a_linked_game_gets():
    rated = rate([mon(level=100, dvs=SHINY), mon(level=100, dvs=FLAWLESS), mon()], Inputs(demand={16: 1}))
    assert [row.reason for row in rated] == [BEST, PERFECT, pcvalue.SUPPLY]


def test_the_one_with_the_most_league_wins_stays_and_goes_last_of_all():
    first, winner, second = mon(level=100, dvs=SHINY), mon(level=80, dvs=GOOD), mon(level=90)
    inputs = Inputs(demand={16: 1}, winner=(16, GOOD))
    rated = rate([first, winner, second], inputs)
    assert [row.reason for row in rated] == [BEST, WINNER, pcvalue.SUPPLY]
    assert rated[1].place() == 'Stays: most League wins' and not gives(rated[1]) and not may_use_up(rated, rated[1])
    assert leaves(first, winner, second, inputs=inputs) == [second, winner]


def test_the_one_with_the_most_league_wins_may_be_the_one_that_stays():
    rated = rate([mon(level=100, dvs=GOOD), mon(level=100)], Inputs(winner=(16, GOOD)))
    assert [row.reason for row in rated] == [BEST, ''] and not may_use_up(rated, rated[0])


def test_a_new_league_record_moves_only_the_species_it_names():
    mons = [mon(level=100, dvs=SHINY), mon(level=80, dvs=GOOD), mon(19), mon(19, dvs=GOOD)]
    before = rate(mons, Inputs())
    after = rate(mons, Inputs(winner=(16, GOOD)), before)
    assert after[1].reason == WINNER and after[3] is before[3]
    assert rate(mons, Inputs(), after)[1].reason == ''


@pytest.mark.parametrize(('one', 'other', 'free'), [
    ({'level': 20, 'dvs': FLAWLESS}, {'level': 100, 'dvs': SHINY}, False),
    ({'level': 20, 'dvs': FLAWLESS}, {'level': 20, 'dvs': GOOD}, False),
    ({'level': 20, 'dvs': FLAWLESS}, {'level': 30, 'dvs': FLAWLESS}, True),
    ({'level': 20, 'dvs': FLAWLESS}, {'level': 30, 'dvs': FLAWLESS, 'requested': 'release'}, False),
    ({'level': 20}, {'dex': 19, 'level': 30}, False),
    ({'level': 20}, {'level': 5}, True),
    ({'level': 20}, {'level': 5, 'requested': 'release'}, False),
    ({'level': 100}, {'level': 99}, False),
    ({'level': 100}, {'level': 40, 'dvs': SHINY}, False),
    ({'level': 100}, {'level': 100, 'dvs': GOOD}, True),
    ({'level': 30, 'dvs': SHINY}, {'level': 100, 'dvs': GOOD}, False),
    ({'level': 30, 'dvs': SHINY}, {'level': 60, 'dvs': SHINY}, True),
    ({'level': 60, 'dvs': SHINY}, {'level': 30, 'dvs': SHINY}, False)])
def test_what_may_be_used_up(one, other, free):
    rated = rate([mon(**one), mon(**other)])
    assert may_use_up(rated, rated[0]) is free


def test_a_plain_one_below_100_beside_a_shiny_is_an_ordinary_second():
    low, second, shiny = mon(level=60), mon(19, dvs=(0, 5, 5, 5, 5)), mon(level=40, dvs=SHINY)
    assert leaves(mon(19, dvs=GOOD), shiny, second, low, mon(dvs=(2, 10, 10, 10, 10)))[:2] == [low, second]


@pytest.mark.parametrize('more', [{'locked': True}, {'role': True}])
@pytest.mark.parametrize('dex, level, dvs', [(16, 5, PLAIN), (16, 100, PLAIN), (16, 50, SHINY), (150, 70, PLAIN), (UNOWN, 5, PLAIN)])
def test_a_locked_one_and_one_in_a_plan_stay(more, dex, level, dvs):
    kept = mon(dex, level, dvs, **more)
    assert leaves(kept, mon(dex, 100, GOOD), mon(dex, 100, (15, 10, 10, 10, 10))) != [kept]
    assert kept not in leaves(kept, mon(dex, 100, GOOD), mon(dex, 100, (15, 10, 10, 10, 10)))
    assert not full(0, lambda: rate([kept, mon(dex), mon(dex)]))


def test_an_egg_and_the_party_stay():
    member = Entry(None, (16, 0), '#16', 5, dvs=PLAIN)
    egg = mon(egg=True)
    assert leaves(egg, member, mon(dvs=GOOD)) == []
    # An egg is no copy that stays, so the only hatched one does.
    assert leaves(egg, mon()) == []


@pytest.mark.parametrize('dvs', [PLAIN, SHINY])
def test_a_member_put_down_at_this_visit_stays(dvs):
    member = mon(dvs=dvs)
    assert leaves(member, mon(level=100, dvs=(15, 10, 10, 10, 10)), inputs=Inputs(team=frozenset({(16, dvs)}))) == []


def test_a_missing_stage_keeps_the_copies_it_needs_until_the_end():
    line = Inputs(evolutions={16: (17,), 17: (18,), 18: ()}, owned=frozenset({16, 19}))
    best, second, third, spare = mon(dvs=GOOD), mon(dvs=(5, 9, 9, 9, 9)), mon(), mon(19)
    gone = leaves(best, second, third, spare, mon(19, dvs=GOOD), inputs=line)
    assert gone[:2] == [third, spare] and best not in gone


def test_what_a_person_asked_to_release_goes_first_and_with_room_to_spare():
    asked, second = mon(level=100, dvs=GOOD, requested='release'), mon()
    assert leaves(mon(), second, asked, headroom=100) == [asked]
    only = mon(25, requested='release')
    assert leaves(only) == []


@pytest.mark.parametrize('dvs', [SHINY, GOOD])
@pytest.mark.parametrize('way', [{'requested': 'release'}, {'stock': True, 'trade': True}])
def test_one_about_to_leave_is_not_the_one_that_stays(way, dvs):
    out, plain, second = mon(level=100, dvs=dvs, **way), mon(dvs=(5, 9, 9, 9, 9)), mon()
    assert plain not in leaves(out, plain, second) and second in leaves(out, plain, second)


def test_a_linked_game_gets_its_copy_before_it_leaves():
    wished = Inputs(demand={16: 1})
    best, second, third = mon(dvs=GOOD), mon(dvs=(5, 9, 9, 9, 9)), mon()
    rows = rate([best, second, third], wished)
    assert [row.reason for row in rows] == [BEST, pcvalue.SUPPLY, '']
    assert gives(rows[1]) and leaves(best, second, third, inputs=wished) == [third, second]


def test_no_circle_with_a_better_copy():
    """A better one just caught stays, and the worse one leaves for it."""
    held = mon(level=30)
    better = mon(dvs=GOOD)
    assert keeps(better, held) and leaves(held, better) == [held]
    assert not keeps(mon(), held) and not keeps(mon(dvs=GOOD), mon(level=100))


def test_no_circle_with_a_plain_one_beside_a_shiny():
    """Once the plain one left, the species is not hunted again. Its shiny trains instead."""
    shiny = mon(level=20, dvs=SHINY)
    assert not keeps(mon(), shiny) and not keeps(mon(dvs=GOOD), shiny)
    assert keeper(rate([shiny, mon(level=100)])).entry == shiny


def test_a_new_entry_and_a_first_shiny_always_come_in():
    assert keeps(mon(25), mon(), headroom=0, room=1, missing=True)
    assert keeps(mon(dvs=SHINY), mon(level=100), headroom=0, room=1)


def test_only_the_rarest_unown_stays_for_good():
    letters = [mon(UNOWN, dvs=(8, attack, defense, 9, 9)) for attack in range(16) for defense in range(0, 16, 3)]
    rows = rate(letters)
    assert sum(row.status == 'floor' for row in rows) == 1
    assert len({row.entry.group for row in rows if row.reason == LETTER}) == len({entry.group for entry in letters}) - 1
    first = next(index for index, row in enumerate(queue(rows)) if row.reason == LETTER)
    assert all(row.reason == LETTER for row in queue(rows)[first:])


def test_everything_pauses_only_when_nothing_may_go():
    locked = rate([mon(locked=True) for _ in range(5)])
    assert full(1, lambda: locked) and not full(1, lambda: locked, True) and full(0, lambda: locked, True)
    assert not full(2, lambda: locked) and not full(None, lambda: locked)
    assert not full(0, lambda: rate([mon(), mon()]))


@pytest.mark.parametrize('species, places', [(151, 240), (251, 280)])
def test_the_rule_never_runs_short(species, places):
    """Thousands of catches, shinies, eggs hatched and levels: ten places come free again after each."""
    rng, held = random.Random(species), []
    for _ in range(3000):
        dex = rng.randint(1, species)
        dvs = SHINY if rng.random() < .1 else tuple(rng.randint(0, 15) for _ in range(5))
        held.append(mon(dex, rng.choice((5, 30, 60, 100)), dvs))
        if len(held) < places - ROOM:
            continue
        gone = {id(row.entry) for row in visit(rate(held), places - len(held))}
        held = [entry for entry in held if id(entry) not in gone]
        assert places - len(held) >= ROOM
    assert {entry.dex for entry in held} == set(range(1, species + 1))
