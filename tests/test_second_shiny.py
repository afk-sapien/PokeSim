"""A second shiny, or a second perfect one, goes only while another of its kind that stays covers it (hold_prized)."""
import random
from dataclasses import replace

import pytest

from pokesim import pcvalue
from pokesim.pcvalue import farewell, incoming, queue, rate, verdict
from test_covered_release import PERFECT, TRAINED, Pc
from test_release_origins import snapshot as gen1_snapshot
from test_release_origins import stored

# The eight Attack values a shiny can have, with the HP that follows.
SHINIES = [(attack % 2 * 8, attack, 10, 10, 10) for attack in (2, 3, 6, 7, 10, 11, 14, 15)]
# The first has the highest DV sum, so it wins a tie.
FIRST, SECOND, THIRD = SHINIES[7], *SHINIES[:2]
SPARES = (44, 4)


def pair(level, one_in, second=SPARES, **fields):
    """A PC with a shiny of ``level``, one in ``one_in``, and the second one, which is returned too."""
    pc = Pc()
    pc.add(level, 0, one_in, dvs=FIRST, stat_exp=())
    return pc, pc.add(second[0], 0, second[1], dvs=SECOND, **{'stat_exp': (), **fields})


@pytest.mark.parametrize('level, one_in, goes', [
    (44, 6, True), (44, 4, True), (50, 4, True), (43, 6, False), (100, 3, False)])
def test_a_second_shiny_goes_only_beside_one_of_its_level_and_as_rare(level, one_in, goes):
    pc, second = pair(level, one_in)
    assert pc.going() == ([second] if goes else [])


def test_it_goes_only_below_five_free_places():
    pc, second = pair(44, 6)
    rated = rate(pc.rows, pc.inputs)
    row = next(row for row in rated if row.entry is second)
    assert not pcvalue.refill_takes(row, 5, rated) and pcvalue.refill_takes(row, 4, rated)
    assert pcvalue.releases(rated, 5, kept=0) == [] and pcvalue.releases(rated, 5, kept=1) == [row]
    # The Gen I visit stops there for a row of the trade stock and for this one.
    assert pcvalue.stocked(rated)(row)


def gen1(copies, free, stat_exp=(0,) * 5):
    from pokesim.policies.strategic import StrategicPolicy
    counts = (20,) * 11 + (20 - free,)
    view = gen1_snapshot([stored(index, level=level, dvs=dvs, stat_exp=stat_exp) for index, (level, dvs) in enumerate(copies)],
                         box_counts=counts)
    policy = StrategicPolicy(7)
    return policy.pc_rated(view), policy, view


def gen2(copies, free, monkeypatch, stat_exp=(0,) * 5):
    from pokesim.gen2.release import release_rated
    from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = Policy()
    policy.data.encounters = [{'species': 16}]
    view = snapshot([mon(index, level=level, dvs=dvs, stat_exp=stat_exp) for index, (level, dvs) in enumerate(copies)], PARTY)
    view.box_counts = (20,) * 13 + (20 - free,)
    return release_rated(policy, view), policy, view


@pytest.mark.parametrize('generation', [1, 2])
def test_both_generations_keep_the_better_shiny_and_every_plain_best(generation, monkeypatch):
    rated = lambda *copies: (gen1(copies, 4) if generation == 1 else gen2(copies, 4, monkeypatch))[0]  # noqa: E731
    common, rare = sorted(SHINIES, key=lambda dvs: rated((44, dvs))[-1].rarity)[::-7]
    plain = (9,) * 5
    going = lambda *copies: [row.entry.slot[1] for row in queue(rated(*copies))]  # noqa: E731
    assert going((44, rare), (44, common)) == [1]
    assert going((43, rare), (44, common)) == [] == going((44, common), (44, rare))[1:]
    assert going((50, common), (44, rare)) == []
    # A plain copy covers no shiny.
    assert going((100, (14, 15, 15, 15, 14)), (5, common)) == []
    # It goes after a plain spare.
    assert going((44, rare), (44, common), (60, (14, 15, 15, 15, 14)), (59, plain)) == [3, 1]


@pytest.mark.parametrize('generation', [1, 2])
def test_neither_generation_starts_a_visit_for_it_with_five_places_free(generation, monkeypatch):
    for free in (4, 5):
        copies = [(44, dvs) for dvs in SHINIES]
        if generation == 1:
            from pokesim.policies.team import release_note, release_target
            _, _, view = gen1(copies, free)
            # A visit under way ends at the reserve once only this kind of spare is left.
            assert release_target(view) is not None and release_note()[2]
        else:
            from pokesim.gen2 import ledger
            from pokesim.gen2.release import refill_takes
            _, policy, view = gen2(copies, free, monkeypatch)
            mon = ledger.storage_unit(policy, view).detail
            assert refill_takes(policy, view, mon.box, mon.position) == (free < 5), free


def test_it_goes_after_everything_else():
    pc, second = pair(44, 6)
    pc.add(5, 70, 5000, dex=19, stat_exp=())
    stock = [pc.add(3, 20, 2 + index, dex=19, stat_exp=()) for index in range(4)]
    pc.add(100, 60, 90, dex=21)
    trained = pc.add(90, 55, 95, dex=21)
    pc.add(95, 61, 92, dex=21)
    pc.add(5, 70, 6000, dex=21, stat_exp=())
    friend = pc.add(3, 20, 3, dex=19, stat_exp=(), friend=True)
    gone = pc.going()
    assert gone[-1] == second and {*stock, trained} <= set(gone[:-1])
    # Only one of the newest arrivals outlasts it.
    assert pc.going(no_place=True) == [*gone, friend]
    rated = rate(pc.rows, pc.inputs)
    assert queue(rated)[-1].entry == pcvalue.releases(rated, len(gone))[-1].entry == second


def test_no_dear_item_or_box_change_puts_a_shiny_before_a_kept_copy(monkeypatch):
    from pokesim.gen2 import ledger
    from test_gen2_storage_ledger import BERRY, PARTY, Policy, mon, snapshot
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = Policy()
    policy.data.encounters = [{'species': 16}, {'species': 19}]
    policy.data.item_attributes[BERRY]['price'] = 60000
    best = {'dvs': (14, 15, 15, 15, 14), 'level': 90, 'stat_exp': TRAINED}
    shinies = [mon(0, dvs=FIRST), mon(1, dvs=FIRST)]
    kept = mon(3, species=19, box=1, dvs=(9,) * 5, level=80, stat_exp=TRAINED, held_item=BERRY)
    units = ledger.box_units(policy, snapshot([*shinies, mon(2, species=19, **best), kept], PARTY))
    order = [unit.detail for unit in sorted(units, key=lambda unit: unit.value) if unit.action == 'release']
    assert order[0] is kept and len(order) == 2


@pytest.mark.parametrize('leaving', [{'locked': True}, {'friend': True}, {'requested': 'release'}, {'stock': True},
                                     {'stock': True, 'trade': True}, {'role': True}])
def test_a_shiny_that_may_leave_covers_no_other(leaving):
    pc = Pc()
    second = pc.add(44, 0, 4, dvs=SECOND, stat_exp=())
    pc.add(50, 0, 6, dvs=FIRST, stat_exp=(), **leaving)
    assert second not in pc.going()
    pc.add(45, 0, 5, dvs=THIRD, stat_exp=())
    assert second in pc.going()


@pytest.mark.parametrize('kind', [{'locked': True}, {'friend': True}, {'stock': True}, {'stock': True, 'trade': True},
                                  {'role': True}])
def test_a_shiny_that_is_locked_or_a_plans_stays(kind):
    pc, _ = pair(100, 6, **kind)
    assert pc.going() == []


@pytest.mark.parametrize('level, one_in, goes', [(100, 6, 1), (100, 5, 1), (100, 3, 0), (99, 6, None), (99, 3, 0)])
@pytest.mark.parametrize('stat_exp', [TRAINED, ()])
def test_a_trained_or_level_100_second_shiny_follows_the_same_rule(level, one_in, goes, stat_exp):
    pc, _ = pair(level, one_in, (100, 4), stat_exp=stat_exp)
    assert pc.going() == ([] if goes is None else [pc.rows[goes]])
    # No trade offers the one at level 100, whether it may go or not.
    assert not pcvalue.gives(rate(pc.rows, pc.inputs)[1])


def test_of_two_equal_shinies_the_trained_one_stays():
    pc, trained = pair(100, 4, (100, 4), stat_exp=TRAINED)
    assert pc.going() == [pc.rows[0]] and trained in pc.rows
    assert not any(map(pcvalue.gives, rate(pc.rows, pc.inputs)))


@pytest.mark.parametrize('generation', [1, 2])
def test_both_generations_let_a_trained_second_shiny_go(generation, monkeypatch):
    def rated(*dvs):
        copies = [(100, one) for one in dvs]
        return (gen1(copies, 4, TRAINED) if generation == 1 else gen2(copies, 4, monkeypatch, TRAINED))[0]
    common, rare = sorted(SHINIES, key=lambda dvs: rated(dvs)[-1].rarity)[::-7]
    assert [row.entry.slot[1] for row in queue(rated(rare, common))] == [1]
    assert queue(rated(rare)) == []


def test_the_party_and_a_member_put_down_at_this_visit_stay():
    pc, second = pair(44, 6)
    assert pc.going(team=frozenset({(16, SECOND)})) == []
    pc.rows[1] = replace(second, slot=None)
    assert pc.going() == []


def test_a_linked_games_wish_holds_as_many_shinies_as_it_needs():
    pc, _ = pair(44, 6)
    assert pc.going(demand={16: 1}) == []


def test_of_equal_twins_and_of_a_chain_the_last_one_stays():
    pc = Pc()
    first = pc.add(44, 0, 6, dvs=FIRST, stat_exp=())
    pc.rows += [replace(first, slot=(1, 0)), replace(first, slot=(1, 1))]
    assert len(pcvalue.lowest(rate(pc.rows, pc.inputs), 3)) == len(pc.going()) == 2
    pc = Pc()
    chain = [pc.add(40 + index, 0, 3 + index, dvs=dvs, stat_exp=()) for index, dvs in enumerate(SHINIES)]
    assert pc.going() == chain[:-1] == [row.entry for row in pcvalue.lowest(rate(pc.rows, pc.inputs), 20)]


@pytest.mark.parametrize('seed', range(40))
def test_every_shiny_let_go_leaves_a_better_one_and_the_rest_level_off(seed):
    rng, pc = random.Random(seed), Pc()
    for _ in range(30):
        pc.add(rng.choice((5, 20, 44, 60, 99)), 0, 3 + rng.randrange(8), dvs=rng.choice(SHINIES), stat_exp=(),
               origin=rng.choice(('caught', 'traded', 'gift', 'reward')), locked=rng.random() < 0.1, friend=rng.random() < 0.1)
    left = [entry for entry in pc.rows if entry not in (gone := pc.going())]
    share = pc.inputs.rarity
    good = [entry for entry in left if not (entry.locked or entry.friend)]
    for entry in gone:
        assert any(other.level >= entry.level and share(16, other.dvs) <= share(16, entry.dvs) for other in good)
    # Those that stay each have a rarity of their own, but for the best and the rarest copy.
    assert len(good) <= len({share(16, entry.dvs) for entry in good}) + 2


def test_a_second_perfect_one_follows_the_same_rule():
    for level, goes in ((44, True), (43, False)):
        pc = Pc()
        pc.add(level, 0, 65536, dvs=PERFECT, stat_exp=(), origin='gift')
        second = pc.add(44, 0, 65536, dvs=PERFECT, stat_exp=())
        for index in range(3):
            pc.add(3, 20, 2 + index, dex=19, stat_exp=())
        assert (second in pc.going()) == (pc.going()[-1] == second) == goes
        # A plain copy covers none.
        pc.add(100, 60, 65536, stat_exp=())
        assert (second in pc.going()) == goes


def test_a_trained_second_perfect_one_is_a_double_for_a_friend_as_before():
    from pokesim.trade.worth import trained_doubles
    pc = Pc()
    pc.add(90, 0, 65536, dvs=PERFECT)
    second = pc.add(80, 0, 65536, dvs=PERFECT)
    assert pc.going() == [second] and trained_doubles(rate(pc.rows, pc.inputs)) == {(1, 2)}


def test_a_new_shiny_is_kept_unless_its_own_visit_would_let_it_go():
    pc = Pc()
    held = pc.add(44, 0, 6, dvs=FIRST, stat_exp=())

    def new(level, one_in):
        pc.shares[THIRD] = 1 / one_in
        return rate([*pc.rows, incoming(16, '#16', level, dvs=THIRD)], pc.inputs)
    # With room each one is kept, and the first or a better one always is.
    assert verdict(new(5, 4)).keep and not verdict(new(5, 4), needed=1).keep
    for level, one_in in ((45, 6), (45, 4), (5, 7)):
        assert verdict(new(level, one_in), needed=9).reason == 'Shiny'
    # A better one lets the held one go in its place.
    better = new(45, 7)
    assert pcvalue.worth(better, headroom=1, room=1).replaces == (held,)
    # A plain spare goes first.
    pc.add(5, 60, 90, dex=19, stat_exp=())
    pc.add(5, 20, 2, dex=19, stat_exp=())
    assert verdict(new(5, 4), needed=1).keep


def test_a_pc_full_of_shinies_parks_and_lets_none_go():
    pc = Pc()
    for index in range(240):
        pc.add(44, 0, 6, dvs=FIRST, dex=index + 1, stat_exp=())
    rated = rate(pc.rows, pc.inputs)
    assert pcvalue.deadlocked(rated, 0) and pcvalue.lowest(rated, 10) == []
    met = pcvalue.worth(rated.adding((incoming(16, '#16', 5, dvs=FIRST),)), headroom=0, room=0)
    assert not met.keep and met.reason == pcvalue.FULL_LOCKED


def test_a_shiny_let_go_sets_no_bar_for_plain_copies():
    pc, second = pair(44, 6)
    row = next(row for row in rate(pc.rows, pc.inputs) if row.entry is second)
    assert pcvalue.may_go(row) and pcvalue.remember({}, row) == {}


def test_the_release_event_names_both_levels():
    pc, second = pair(50, 6)
    pc.add(100, 60, 500)
    rated = rate(pc.rows, pc.inputs)
    text = farewell(rated, next(row for row in rated if row.entry is second))
    assert text.startswith('Another has its level and is as rare. Score ') and 'Shiny +900' in text
    assert text.endswith('It was Lv 44 and a shiny one at Lv 50 stays')
    pc.rows[1] = replace(second, dvs=PERFECT, requested='release')
    rated = rate(pc.rows, pc.inputs)
    assert farewell(rated, rated[1]).endswith('It was Lv 44 and no other perfect one is sure to stay')


def test_a_rating_with_one_more_shiny_equals_a_fresh_one():
    pc, _ = pair(44, 6)
    extra = incoming(16, '#16', 60, dvs=THIRD)
    pc.shares[THIRD] = 1 / 9
    assert list(rate(pc.rows, pc.inputs).adding((extra,))) == list(rate([*pc.rows, extra], pc.inputs))
