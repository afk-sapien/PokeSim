"""A second shiny, or a second perfect one, goes only while another of its kind that stays covers it (hold_prized)."""
import random
from dataclasses import replace

import pytest

from pokesim import pcvalue
from pokesim.pcvalue import Entry, Inputs, farewell, incoming, queue, rate, verdict
from test_release_origins import snapshot as gen1_snapshot
from test_release_origins import stored

PERFECT, TRAINED = (15,) * 5, (30000,) * 5
# The eight Attack values a shiny can have, with the HP that follows.
SHINIES = [(attack % 2 * 8, attack, 10, 10, 10) for attack in (2, 3, 6, 7, 10, 11, 14, 15)]
# The first has the highest DV sum, so it wins a tie.
FIRST, SECOND, THIRD = SHINIES[7], *SHINIES[:2]


class Pc:
    """Copies written as level, DVs and "one in N"."""
    def __init__(self):
        self.shares, self.rows = {}, []
        self.inputs = Inputs(rarity=lambda dex, dvs: self.shares.get(tuple(dvs)))

    def add(self, level, dvs, one_in, dex=16, **fields):
        self.shares[dvs] = 1 / one_in
        place = len(self.rows)
        self.rows.append(Entry((place // 20, place % 20), (dex, 0), f'#{dex}', level, dvs=dvs, **fields))
        return self.rows[-1]

    def going(self, **inputs):
        """What a full PC lets go, one at a time with a new rating after each."""
        left, gone = list(self.rows), []
        while (line := pcvalue.lowest(rate(left, replace(self.inputs, **inputs)), 1)):
            gone.append(line[0].entry)
            left.remove(line[0].entry)
        return gone


def pair(level, one_in, second=(44, 4), **fields):
    """A PC with a shiny of ``level``, one in ``one_in``, and the second one, which is returned too."""
    pc = Pc()
    pc.add(level, FIRST, one_in)
    return pc, pc.add(second[0], SECOND, second[1], **fields)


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


def gen1(copies, free):
    from pokesim.policies.strategic import StrategicPolicy
    counts = (20,) * 11 + (20 - free,)
    view = gen1_snapshot([stored(index, level=level, dvs=dvs) for index, (level, dvs) in enumerate(copies)], box_counts=counts)
    policy = StrategicPolicy(7)
    return policy.pc_rated(view), policy, view


def gen2(copies, free, monkeypatch):
    from pokesim.gen2.release import release_rated
    from test_gen2_storage_ledger import PARTY, Policy, mon, snapshot
    monkeypatch.setattr('pokecore.gen2.breeding.breeding_stock', lambda data, species: set())
    policy = Policy()
    policy.data.encounters = [{'species': 16}]
    view = snapshot([mon(index, level=level, dvs=dvs) for index, (level, dvs) in enumerate(copies)], PARTY)
    view.box_counts = (20,) * 13 + (20 - free,)
    return release_rated(policy, view), policy, view


@pytest.mark.parametrize('generation', [1, 2])
def test_both_generations_keep_the_better_shiny(generation, monkeypatch):
    rated = lambda *copies: (gen1(copies, 4) if generation == 1 else gen2(copies, 4, monkeypatch))[0]  # noqa: E731
    common, rare = sorted(SHINIES, key=lambda dvs: rated((44, dvs))[-1].rarity)[::-7]
    going = lambda *copies: [row.entry.slot[1] for row in queue(rated(*copies))]  # noqa: E731
    assert going((44, rare), (44, common)) == [1]
    assert going((43, rare), (44, common)) == []
    assert going((50, common), (44, rare)) == []
    # A plain copy covers no shiny.
    assert going((100, (14, 15, 15, 15, 14)), (5, common)) == []
    # It goes after a plain spare.
    assert going((44, rare), (44, common), (60, (14, 15, 15, 15, 14)), (59, (9,) * 5)) == [3, 1]


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('free', [4, 5])
def test_neither_generation_lets_it_go_with_five_places_free(generation, free, monkeypatch):
    copies = [(44, dvs) for dvs in SHINIES]
    if generation == 1:
        from pokesim.policies.team import release_note, release_target
        # The note ends a visit under way at the reserve (StrategicPolicy._make_room).
        assert release_target(gen1(copies, free)[2]) is not None and release_note()[2]
    else:
        from pokesim.gen2 import ledger
        from pokesim.gen2.release import refill_takes
        _, policy, view = gen2(copies, free, monkeypatch)
        mon = ledger.storage_unit(policy, view).detail
        assert refill_takes(policy, view, mon.box, mon.position) == (free < 5)


def test_it_goes_after_everything_else():
    pc, second = pair(44, 6)
    pc.add(5, (13,) * 5, 5000, dex=19)
    stock = [pc.add(3, (index + 1,) * 5, 2 + index, dex=19) for index in range(4)]
    pc.add(90, (9,) * 5, 90, dex=21, stat_exp=TRAINED)
    trained = pc.add(80, (8,) * 5, 80, dex=21, stat_exp=TRAINED)
    friend = pc.add(3, (7,) * 5, 3, dex=19, friend=True)
    gone = pc.going()
    assert gone[-1] == second and {*stock, trained, friend} == set(gone[:-1])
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
    second = pc.add(44, SECOND, 4)
    pc.add(50, FIRST, 6, **leaving)
    assert second not in pc.going()
    pc.add(45, THIRD, 5)
    assert second in pc.going()


@pytest.mark.parametrize('kind', [{'locked': True}, {'friend': True}, {'stock': True}, {'stock': True, 'trade': True},
                                  {'role': True}, {'stat_exp': TRAINED}])
def test_a_shiny_that_is_locked_trained_a_friends_or_a_plans_stays(kind):
    pc, _ = pair(100, 6, **kind)
    assert pc.going() == []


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
    first = pc.add(44, FIRST, 6)
    pc.rows += [replace(first, slot=(1, 0)), replace(first, slot=(1, 1))]
    assert len(pcvalue.lowest(rate(pc.rows, pc.inputs), 3)) == len(pc.going()) == 2
    pc = Pc()
    chain = [pc.add(40 + index, dvs, 3 + index) for index, dvs in enumerate(SHINIES)]
    assert pc.going() == chain[:-1] == [row.entry for row in pcvalue.lowest(rate(pc.rows, pc.inputs), 20)]


@pytest.mark.parametrize('seed', range(40))
def test_every_shiny_let_go_leaves_a_better_one_and_the_rest_level_off(seed):
    rng, pc = random.Random(seed), Pc()
    for _ in range(30):
        pc.add(rng.choice((5, 20, 44, 60, 99)), rng.choice(SHINIES), 3 + rng.randrange(8),
               origin=rng.choice(('caught', 'traded', 'gift', 'reward')), locked=rng.random() < 0.1, friend=rng.random() < 0.1)
    left = [entry for entry in pc.rows if entry not in (gone := pc.going())]
    share = pc.inputs.rarity
    good = [entry for entry in left if not (entry.locked or entry.friend)]
    for entry in gone:
        assert any(other.level >= entry.level and share(16, other.dvs) <= share(16, entry.dvs) for other in good)
    # Those that stay each have a rarity of their own, but for the best and the rarest copy.
    assert len(good) <= len({share(16, entry.dvs) for entry in good}) + 2


@pytest.mark.parametrize('level, goes', [(44, True), (43, False)])
def test_a_second_perfect_one_follows_the_same_rule(level, goes):
    pc = Pc()
    pc.add(level, PERFECT, 65536, origin='gift')
    second = pc.add(44, PERFECT, 65536)
    for index in range(3):
        pc.add(3, (index + 1,) * 5, 2 + index, dex=19)
    assert (second in pc.going()) == (pc.going()[-1] == second) == goes


def test_a_trained_second_perfect_one_is_a_double_for_a_friend_as_before():
    from pokesim.trade.worth import trained_doubles
    pc = Pc()
    pc.add(90, PERFECT, 65536, stat_exp=TRAINED)
    second = pc.add(80, PERFECT, 65536, stat_exp=TRAINED)
    assert pc.going() == [second] and trained_doubles(rate(pc.rows, pc.inputs)) == {(1, 2)}


def test_a_new_shiny_is_kept_unless_its_own_visit_would_let_it_go():
    pc = Pc()
    held = pc.add(44, FIRST, 6)

    def new(level, one_in):
        pc.shares[THIRD] = 1 / one_in
        return rate([*pc.rows, incoming(16, '#16', level, dvs=THIRD)], pc.inputs)
    # With room each one is kept, and the first or a better one always is.
    assert verdict(new(5, 4)).keep and not verdict(new(5, 4), needed=1).keep
    for level, one_in in ((45, 6), (45, 4), (5, 7)):
        assert verdict(new(level, one_in), needed=9).reason == 'Shiny'
    # A better one lets the held one go in its place.
    assert pcvalue.worth(new(45, 7), headroom=1, room=1).replaces == (held,)
    # A plain spare goes first.
    pc.add(5, (12,) * 5, 90, dex=19)
    pc.add(5, (4,) * 5, 2, dex=19)
    assert verdict(new(5, 4), needed=1).keep


def test_a_pc_full_of_shinies_parks_and_lets_none_go():
    pc = Pc()
    for index in range(240):
        pc.add(44, FIRST, 6, dex=index + 1)
    rated = rate(pc.rows, pc.inputs)
    assert pcvalue.deadlocked(rated, 0) and pcvalue.lowest(rated, 10) == []
    met = pcvalue.worth(rated.adding((incoming(16, '#16', 5, dvs=FIRST),)), headroom=0, room=0)
    assert not met.keep and met.reason == pcvalue.FULL_LOCKED


def test_the_release_event_names_both_levels():
    pc, second = pair(50, 6)
    pc.add(100, (12,) * 5, 500, stat_exp=TRAINED)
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
