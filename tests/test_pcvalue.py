import random
from collections import Counter
from dataclasses import replace

import pytest

from pokesim import pcvalue
from pokesim.pcvalue import Entry, Inputs, LAST_COPY, ROLE_COPIES, queue, rate

PLAIN = (8, 8, 8, 8, 8)
SHINY = (10, 10, 10, 10, 10)


def mon(dex, slot, level=20, dvs=PLAIN, **fields):
    return Entry(slot, (dex, 0), f'#{dex}', level, dvs=dvs, stat_exp=(0,) * 5, **fields)


def test_a_shiny_waits_while_any_plain_spare_is_left():
    # One shiny is the best copy and the perfect one the rarest, so the second shiny is a spare.
    rows = [mon(16, (0, 0), dvs=SHINY), mon(16, (0, 1), level=100, dvs=(15,) * 5), mon(16, (0, 2)),
            mon(16, (0, 3), dvs=SHINY), mon(16, (0, 4), dvs=(13, 15, 15, 14, 15)),
            mon(19, (1, 0), level=90), mon(19, (1, 1), level=100), mon(19, (1, 2), dvs=(14, 15, 15, 15, 14))]
    line = queue(rate(rows))
    shiny = [row for row in line if row.entry.dvs == SHINY]
    assert len(shiny) == 1 and line.index(shiny[0]) == len(line) - 1


def test_the_best_copy_stays_and_the_last_copy_needs_its_name():
    only = mon(25, (0, 0))
    best, spare = mon(26, (0, 1), level=50), mon(26, (0, 2))
    rated = {row.entry: row for row in rate([only, best, spare])}
    assert rated[only].reason == 'Only copy' and rated[best].reason == 'Best copy'
    assert [row.entry for row in queue(rated.values())] == [spare]
    asked = rate([Entry(**{**vars(only), 'requested': 'release'})])
    assert not queue(asked)
    named = rate([Entry(**{**vars(only), 'requested': LAST_COPY})])
    assert len(queue(named)) == 1


RAISED = (30000,) * 5


@pytest.mark.parametrize('changes, stays, goes', [
    ({}, {}, True),
    ({'level': 100}, {}, False),
    ({}, {'level': 40}, False),
    ({'dvs': (9, 8, 8, 8, 8)}, {}, False),
    ({'locked': True}, {}, False), ({'role': True}, {}, False), ({'friend': True}, {}, False),
    ({'requested': 'release'}, {}, False), ({'origin': 'legendary'}, {}, False)])
def test_a_trained_double_goes_only_while_a_higher_copy_no_worse_stays(changes, stays, goes):
    from pokesim.trade.worth import trained_doubles
    copies = [replace(mon(16, (0, 0), dvs=(12,) * 5), level=60, stat_exp=(60000,) * 5),
              replace(mon(16, (0, 1)), level=50, stat_exp=RAISED)]
    copies = [replace(copies[0], **{'dvs': (8,) * 5, **stays}), replace(copies[1], **changes)]
    assert ((1, 2) in trained_doubles(rate(copies))) is goes


def test_a_full_pc_deadlocks_only_when_every_slot_is_locked_or_a_kept_best():
    rng = random.Random(7)
    for _ in range(300):
        rows = []
        for index in range(rng.randrange(1, 30)):
            slot = None if rng.random() < 0.1 else (index // 20, index % 20)
            rows.append(mon(rng.choice((1, 4, 7, 25, 133)), slot, rng.randrange(2, 101),
                            tuple(rng.randrange(16) for _ in range(5)), egg=rng.random() < 0.05,
                            locked=rng.random() < 0.2, role=rng.random() < 0.1, stock=rng.random() < 0.2))
        rated = rate(rows, Inputs(demand={rng.choice((1, 4)): rng.randrange(3)}))
        stuck = all(row.reason in ('Keep', 'In the party', 'Egg', 'Only copy', 'Best copy', 'Rarest copy',
                                   'Needed', 'Trained', 'Plan role')
                    for row in rated)
        assert pcvalue.deadlocked(rated, 0) == stuck
        assert not pcvalue.deadlocked(rated, 1)


def test_a_new_game_with_room_is_not_full():
    rated = rate([mon(1, None), mon(4, (0, 0)), mon(7, (0, 1))])
    assert not queue(rated) and not pcvalue.deadlocked(rated, 18)
    assert pcvalue.deadlocked(rated, 0)


def test_a_plan_role_is_a_floor_that_only_a_request_takes():
    plain, trainee, stock, spare = (mon(133, (0, 0), level=60), mon(133, (0, 1), role=True),
                                    mon(133, (0, 2), level=30, stock=True), mon(133, (0, 3), level=40, dvs=(2,) * 5))
    rated = {row.entry: row for row in rate([plain, trainee, stock, spare])}
    # A role protects its copy and gives it no points, so the plain one is still the best.
    assert rated[trainee].status == rated[stock].status == 'floor' and rated[plain].reason == 'Best copy'
    assert rated[trainee].reason == rated[stock].reason == 'Plan role'
    assert [row.entry for row in queue(rated.values())] == [spare]
    asked = rate([plain, mon(133, (0, 4), level=30, role=True), Entry(**{**vars(trainee), 'requested': 'release'})])
    assert [row.entry.slot for row in queue(asked)][0] == (0, 1)


def test_stock_above_the_cap_stays_a_spare():
    rows = [mon(133, (0, index), level=10 + index, stock=True) for index in range(6)]
    rated = rate(rows)
    floors = [row for row in rated if row.status == 'floor']
    assert len(floors) == ROLE_COPIES and len(queue(rated)) == len(rows) - ROLE_COPIES


def test_requests_lead_the_visit_order():
    rows = [mon(16, (0, 0), level=90), *(mon(16, (1, index)) for index in range(4)),
            mon(19, (2, 0), level=90), Entry(**{**vars(mon(19, (2, 1), level=80)), 'requested': 'release'})]
    chosen = pcvalue.releases(rate(rows), 3, active_box=1)
    assert chosen[0].entry.slot == (2, 1)


def stock_rows():
    """Six spares of one species and one of another, beside the copies that stay."""
    return [mon(16, (0, 0), level=90), *(mon(16, (0, 1 + index), level=20 + index) for index in range(6)),
            mon(19, (1, 0), level=90), mon(19, (1, 1), level=5)]


def test_the_trade_stock_is_four_spares_of_different_species_where_possible_and_goes_last():
    rated = rate(stock_rows())
    stock = {row.entry.slot for row in filter(pcvalue.stocked(rated), rated)}
    # The cartridge puts a catch at the front of its box, so the lowest places are the newest.
    assert stock == {(1, 1), (0, 1), (0, 2), (0, 3)}
    assert {row.entry.slot for row in pcvalue.lowest(rated, 3)} == {(0, 4), (0, 5), (0, 6)}
    assert {row.entry.slot for row in pcvalue.queue(rated)[-4:]} == stock


def test_the_trade_stock_holds_the_species_hardest_to_get_again():
    # Pidgey is wild and Pidgeotto only evolves from it. Snorlax and Eevee are neither, and Rattata is the newest.
    hard = pcvalue.hard_to_get({16, 19, 21, 23}, {16: (17,), 17: (18,), 133: (134,)})
    assert [hard.get(dex, 0) for dex in (16, 17, 18, 133, 134, 143)] == [0, 1, 1, 2, 2, 2]
    rows = [mon(dex, (box, place), level=90 if box else 20) for place, dex in enumerate((19, 21, 23, 16, 17, 143, 133))
            for box in (0, 1)]
    rated = rate(rows, Inputs(hard=hard))
    place = pcvalue.stocked(rated)
    assert {row.entry.dex for row in rated if place(row) == 1} == {143, 133, 17, 19}


@pytest.mark.parametrize('version', ['red', 'blue'])
def test_a_gen1_snorlax_fossil_or_prize_is_harder_to_get_than_an_evolved_wild_one(version):
    from pokesim.policies.team import hard_to_get
    hard = hard_to_get(version)
    # Snorlax, Omanyte, Porygon, Eevee and its Vaporeon, then Pidgeot, then Pidgey.
    assert [hard.get(dex, 0) for dex in (143, 138, 137, 133, 134, 18, 16)] == [2, 2, 2, 2, 2, 1, 0]


def test_the_trade_stock_goes_only_when_a_catch_needs_the_room():
    rated = rate(stock_rows())
    last = next(row for row in rated if row.entry.slot == (1, 1))
    assert not pcvalue.refill_takes(last, 5, rated) and pcvalue.refill_takes(last, 4, rated)
    assert len(pcvalue.releases(rated, 7, kept=0)) == 3
    assert len(pcvalue.releases(rated, 7, kept=5)) == 5


def test_a_trained_shiny_or_requested_copy_is_no_trade_stock():
    rows = [mon(16, (0, 0), level=90), replace(mon(16, (0, 1)), stat_exp=RAISED), replace(mon(16, (0, 2)), stat_exp=RAISED),
            replace(mon(16, (0, 3)), requested='release'), mon(16, (0, 4), dvs=SHINY), mon(16, (0, 5), dvs=SHINY)]
    rated = rate(rows)
    place = pcvalue.stocked(rated)
    assert [row.entry.slot for row in rated if place(row) == 1] == [(0, 0)]
    # One trained copy covers the other.
    assert [row.entry.dvs for row in pcvalue.releases(rated, 4)] == [PLAIN, PLAIN, PLAIN, SHINY]
    # A refill that leaves the stock alone leaves the shiny alone too.
    assert [row.entry.slot for row in pcvalue.releases(rated, 4, kept=0)] == [(0, 3), (0, 2)]


def test_linked_demand_counts_as_wishes():
    rows = [mon(16, (0, 0), level=90), mon(16, (0, 1))]
    plain = rate(rows)[1].score
    wished = rate(rows, Inputs(wishes={16: 3}))[1]
    assert wished.score == plain + pcvalue.WEIGHTS['demand_cap'] and 'Wanted in trade' in wished.describe()


def test_the_last_copy_confirm_ignores_spelling_marks():
    for name, typed in (('Mr. Mime', 'mr mime'), ('Nidoran♀', 'Nidoran F'), ("Farfetch'd", 'FARFETCHD'),
                        ('Mr.Mime', 'Mr. Mime')):
        row = rate([Entry((0, 0), (122, 0), name, 20)])[0]
        assert pcvalue.request_value(row, typed) == LAST_COPY


def test_the_breakdown_names_each_part():
    row = rate([mon(6, None), mon(6, (0, 0), level=100, dvs=SHINY)])[1]
    assert row.describe().startswith('Best copy. Score ')
    assert 'Shiny +900' in row.describe() and 'Rarity 1 in 2 +61' in row.describe()
    assert 'Lv' not in row.describe()


def internal(dex):
    from pokesim.investment import _internal
    return _internal()[dex]


def test_a_special_attacker_scores_without_attack():
    from pokesim.investment import dex_rarity, families, potential_power
    from pokesim.rarity import attack_weight
    assert families().forms(internal(65))[0][1] == 0
    assert attack_weight((24,), [(90, 100, 24)]) == 0 and attack_weight((0,), [(85, 100, 0)]) == 1
    assert attack_weight((0, 24), [(90, 100, 24), (85, 100, 0)]) == 0.5
    # An Attack DV of 15 sets 8 in the HP DV, so the Attack 0 copy needs a little more elsewhere to win.
    low, high = (7, 0, 15, 15, 15), (8, 15, 14, 14, 14)
    alakazam = internal(65)
    assert potential_power({'species': alakazam, 'dvs': low}) > potential_power({'species': alakazam, 'dvs': high})
    assert dex_rarity(65, low) < dex_rarity(65, high)
    rows = rate([mon(65, (0, 0), dvs=high), mon(65, (0, 1), dvs=low)], Inputs(rarity=dex_rarity))
    assert rows[1].reason == 'Best copy' and rows[0].status == 'spare'


def test_the_attack_weight_follows_the_side_that_wins_by_a_quarter():
    from pokesim.rarity import attack_weight
    # Gengar: Dream Eater 100 against a same-type Lick of 30, Ghost being physical.
    assert attack_weight((8, 3), [(20, 100, 8), (100, 100, 24)]) == 0
    assert attack_weight((3,), [(100, 100, 0), (80, 100, 20)]) == 1
    assert attack_weight((3,), [(99, 100, 0), (80, 100, 20)]) == 0.5
    assert attack_weight((3,), [(80, 100, 0), (80, 100, 20)]) == 0.5
    assert attack_weight((3,), [(80, 100, 0), (100, 100, 20)]) == 0
    assert attack_weight((0, 0), []) == 1 and attack_weight((24, 24), []) == 0


def test_the_move_pool_adds_only_the_machines_the_bot_teaches():
    import os
    import pytest
    import pokesim.policies  # noqa: F401  (tm_shop imports through the policies package)
    from pokesim.investment import families, taught_machines
    from pokesim.strategy_data import MOVES
    from pokesim.tm_shop import LIMITED, RENEWABLE
    if not os.path.isfile(os.environ.get('ROM_PATH', '')):
        pytest.skip('Set ROM_PATH to a Red or Blue cartridge')
    taught = {MOVES[move]['name'] for moves in taught_machines().values() for move in moves}
    # One-time TMs and Cut, Surf and Strength, never a renewable mart TM such as Hyper Beam.
    assert {'THUNDERBOLT', 'SURF', 'STRENGTH'} <= taught and 'HYPER_BEAM' not in taught
    assert len(LIMITED) == 50 - len(RENEWABLE)
    # Voltorb learns no Electric move by level, so Electrode's Attack counts only with Thunderbolt.
    assert families().forms(internal(101))[0][1] == 0


@pytest.fixture
def cartridge(monkeypatch, tmp_path):
    """Point ROM_PATH at a path, or unset it with None, and build the move pools again from it."""
    from pokesim import config, investment

    def point(path):
        if path is None:
            monkeypatch.delenv('ROM_PATH', raising=False)
            path = tmp_path / 'absent' / 'pokered.gb'
        else:
            monkeypatch.setenv('ROM_PATH', str(path))
        monkeypatch.setattr(config, 'ROM_PATH', path)
        # A run booted earlier in this process would stand in for ROM_PATH.
        monkeypatch.setattr(investment, '_cartridge', None)
        investment._pool.cache_clear()
    yield point
    investment._pool.cache_clear()


def test_a_run_without_a_cartridge_counts_only_the_hms(cartridge):
    from pokesim.investment import TAUGHT_HMS, dex_rarity, families, rating_problem, taught_machines
    cartridge(None)
    taught = taught_machines()
    assert set().union(*taught.values()) == TAUGHT_HMS
    assert families() is not None and rating_problem() is None
    assert dex_rarity(16, (0, 4, 4, 4, 4)) is not None


@pytest.mark.parametrize('failure', ['missing', 'unverified'])
def test_a_configured_cartridge_that_cannot_be_read_rates_and_releases_nothing(cartridge, tmp_path, monkeypatch,
                                                                               caplog, failure):
    import hashlib
    import logging
    from pokesim import catches, investment, policies  # noqa: F401  (tm_shop imports through the policies package)
    from pokesim import tm_shop
    from pokesim.rarity import RatingUnavailable
    rom = tmp_path / 'pokered.gb'
    if failure == 'unverified':
        rom.write_bytes(b'a tracked cartridge whose TM table does not verify')
        monkeypatch.setattr(catches, 'TRACKED', catches.TRACKED | {hashlib.sha1(rom.read_bytes()).hexdigest()})

        def unverified(data):
            raise ValueError('The cartridge TM move table could not be verified')
        monkeypatch.setattr(tm_shop, 'cartridge_data', unverified)
    cartridge(rom)
    with caplog.at_level(logging.ERROR, logger='pokesim.investment'):
        with pytest.raises(RatingUnavailable):
            investment.families()
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1 and 'will not rate or release' in errors[0].getMessage()
    assert investment.rating_problem() == ('The cartridge TM move table could not be verified.'
                                           if failure == 'unverified' else
                                           'The cartridge could not be read (No such file or directory).')
    copy = {'species': internal(16), 'dvs': (0, 4, 4, 4, 4)}
    assert investment.potential_power(copy) is None and investment.rarity(copy) is None
    table = Inputs(rarity=investment.dex_rarity)
    held = [mon(16, (0, 0), dvs=(0, 4, 4, 4, 4)), mon(16, (0, 1), dvs=(0, 2, 2, 2, 2)), mon(17, (0, 2))]
    rows = rate(held, table)
    assert [row.reason for row in rows] == ['Not rated', 'Not rated', 'Only copy']
    assert queue(rows) == [] and pcvalue.releases(rows, 3) == []
    assert not judge(mon(16, (0, 3), dvs=(0, 12, 12, 12, 12)), held, table).keep
    assert judge(mon(18, (0, 3)), held, table, missing=True).keep
    # The owner may still release a copy, and the only copy still needs its name.
    asked = rate([Entry(**{**vars(held[1]), 'requested': 'release'}), held[0],
                  Entry(**{**vars(held[2]), 'requested': 'release'})], table)
    assert [row.entry.slot for row in queue(asked)] == [(0, 1)]
    assert investment.automatic_trade_protected({'species': internal(16), 'dvs': [0, 2, 2, 2, 2], 'level': 5}, [])
    assert len([record for record in caplog.records if record.levelno == logging.ERROR]) == 1


def test_a_run_rates_with_the_tms_of_the_cartridge_it_booted_not_rom_path(cartridge, tmp_path, monkeypatch):
    """A scenario picks its cartridge by hash, so ROM_PATH can name a file the run never plays."""
    import hashlib
    from pokesim import catches, investment, policies  # noqa: F401  (tm_shop imports through the policies package)
    from pokesim import tm_shop
    from pokesim.rarity import RatingUnavailable
    cartridge(tmp_path / 'other' / 'pokered.gb')
    with pytest.raises(RatingUnavailable):
        investment.families()
    booted = tmp_path / 'booted.gb'
    booted.write_bytes(b'the cartridge the run booted')
    monkeypatch.setattr(catches, 'TRACKED', catches.TRACKED | {hashlib.sha1(booted.read_bytes()).hexdigest()})
    item, thunderbolt, pikachu = min(tm_shop.LIMITED), 85, internal(25)
    monkeypatch.setattr(tm_shop, 'cartridge_data', lambda data: ({item: thunderbolt}, {pikachu: [item]}))
    investment.use_cartridge(booted)
    assert investment.families() is not None and investment.rating_problem() is None
    assert thunderbolt in investment.taught_machines()[pikachu]


def test_a_copy_scores_as_its_best_final_form():
    from pokesim.investment import potential_power
    dvs = (9, 12, 7, 14, 3)
    assert potential_power({'species': internal(92), 'dvs': dvs}) == potential_power({'species': internal(94), 'dvs': dvs})
    branches = [potential_power({'species': internal(dex), 'dvs': dvs}) for dex in (134, 135, 136)]
    assert potential_power({'species': internal(133), 'dvs': dvs}) == max(branches)


# A rarity table for the worth tests: the held copy, one 1.5 times rarer and one twice as rare.
HELD, RARER, RAREST = (0, 4, 4, 4, 4), (0, 6, 6, 6, 6), (0, 8, 8, 8, 8)
TAILS = {HELD: 0.3, RARER: 0.2, RAREST: 0.15, (0, 2, 2, 2, 2): 0.9}
TABLE = Inputs(rarity=lambda dex, dvs: TAILS.get(tuple(dvs)))


def judge(candidate, held, inputs=Inputs(), **options):
    """pcvalue.worth for ``candidate`` beside the ``held`` entries, rated as a release rates them."""
    return pcvalue.worth(rate([*held, candidate], inputs), **options)


def test_a_new_copy_is_kept_only_when_twice_as_rare():
    held = [mon(16, (0, 0), dvs=HELD)]
    assert not judge(mon(16, (0, 1), dvs=RARER), held, TABLE).keep
    found = judge(mon(16, (0, 1), dvs=RAREST), held, TABLE)
    assert found.keep and found.rarity == 0.15 and found.best == 0.3
    assert pcvalue.improvement(found) == 'Rarer' and not pcvalue.improvement(judge(mon(16, (0, 1), dvs=RARER), held, TABLE))
    assert judge(mon(16, (0, 1), dvs=RARER), [mon(16, (0, 0), dvs=())], TABLE).keep
    assert not judge(mon(16, (0, 1), dvs=()), held, TABLE).keep


def test_a_missing_entry_and_a_shiny_are_always_kept():
    held = [mon(16, (0, 0), dvs=(15,) * 5)]
    assert judge(mon(16, (0, 1), dvs=(0, 2, 2, 2, 2)), held, missing=True).keep
    shiny = judge(mon(16, (0, 1), dvs=(0, 2, 10, 10, 10)), held)
    assert shiny.keep and pcvalue.improvement(shiny) == 'Shiny' and 'Shiny' in shiny.reasons
    assert not judge(mon(16, (0, 1), dvs=(0, 2, 2, 2, 2)), held).keep


# Squirtle, Wartortle and Blastoise.
SQUIRTLE = {7: (8,), 8: (9,), 9: ()}


def test_a_bred_squirtle_is_kept_for_the_stages_the_pokedex_lacks():
    held = [mon(7, (0, 0), dvs=HELD)]
    bred = mon(7, (0, 1), dvs=(0, 2, 2, 2, 2))
    family = Inputs(rarity=TABLE.rarity, evolutions=SQUIRTLE, owned=frozenset({7}))
    found = judge(bred, held, family)
    assert found.keep and found.reason == pcvalue.FAMILY and pcvalue.improvement(found) == pcvalue.FAMILY
    # One Squirtle for each missing stage, the best copy among them, so a third Squirtle is a spare.
    assert not judge(mon(7, (0, 2), dvs=(0, 2, 2, 2, 2)), [*held, bred], family).keep
    # A held Wartortle evolves for Blastoise, so the bred Squirtle is a spare.
    caught = Inputs(rarity=TABLE.rarity, evolutions=SQUIRTLE, owned=frozenset({7, 8}))
    assert not judge(bred, [*held, mon(8, (0, 5))], caught).keep
    assert [pcvalue.family_need({7: 1, 8: 1}, caught)(dex) for dex in (7, 8)] == [0, 1]
    assert not judge(bred, held, Inputs(rarity=TABLE.rarity, evolutions=SQUIRTLE, owned=frozenset({7, 8, 9}))).keep
    assert not judge(bred, held, TABLE).keep
    assert [pcvalue.family_need({7: 1}, family)(dex) for dex in (7, 8)] == [2, 0]


def test_a_catch_before_the_champion_is_not_taken_for_its_family_alone():
    held = [mon(7, (0, 0), dvs=HELD)]
    family = Inputs(rarity=TABLE.rarity, evolutions=SQUIRTLE, owned=frozenset({7}))
    found = judge(mon(7, (0, 1), dvs=(0, 2, 2, 2, 2)), held, family, story=True)
    assert not found.keep and found.reason == pcvalue.STORY_FIRST and not pcvalue.improvement(found)
    assert judge(mon(7, (0, 1), dvs=RAREST), held, family, story=True).keep
    assert judge(mon(8, (0, 1), dvs=(0, 2, 2, 2, 2)), held, family, story=True, missing=True).keep
    assert judge(mon(7, (0, 1), dvs=(0, 2, 10, 10, 10)), held, family, story=True).keep


def test_a_catch_before_the_champion_is_not_taken_because_the_pc_still_needs_copies():
    # The new copy ranks first beside the held one but is not twice as rare.
    held = [mon(7, (0, 0), dvs=HELD)]
    family = Inputs(rarity=TABLE.rarity, evolutions=SQUIRTLE, owned=frozenset({7}))
    found = judge(mon(7, (0, 1), dvs=RARER), held, family, story=True)
    assert not found.keep and found.reason == pcvalue.STORY_FIRST and not pcvalue.improvement(found)
    assert judge(mon(7, (0, 1), dvs=RARER), held, family).reason == 'Needed'
    assert judge(mon(7, (0, 1), dvs=RAREST), held, family, story=True).keep


def test_a_family_copy_before_the_champion_is_refused_when_no_held_copy_has_dvs():
    # A gift has no DVs before it arrives, and none of the held copies has DVs to rate.
    held = [mon(7, (0, 0), dvs=())]
    family = Inputs(rarity=TABLE.rarity, evolutions=SQUIRTLE, owned=frozenset({7}))
    assert judge(mon(7, (0, 1), dvs=()), held, family).reason == pcvalue.FAMILY
    found = judge(mon(7, (0, 1), dvs=()), held, family, story=True)
    assert not found.keep and found.reason == pcvalue.STORY_FIRST
    pidgey = Inputs(rarity=TABLE.rarity, evolutions={16: (17,), 17: (18,), 18: ()}, owned=frozenset({16, 17}))
    found = judge(mon(16, (0, 1), dvs=RARER), [mon(17, (0, 0), dvs=HELD)], pidgey, story=True)
    assert found.keep and found.reason == 'Only copy'


def test_an_open_hunt_locks_its_best_candidate():
    held = [mon(16, (0, 0), dvs=HELD), mon(16, (0, 1), dvs=(0, 2, 2, 2, 2))]
    hunt = Inputs(rarity=TABLE.rarity, focus=frozenset({16}))
    rows = rate(held, hunt)
    assert rows[0].reason == pcvalue.HUNT_BEST and pcvalue.locked(rows[0]) and not pcvalue.locked(rows[1])
    found = judge(mon(16, (0, 2), dvs=RAREST), held, hunt)
    assert found.keep and found.reason == 'Rarer' and pcvalue.locked(rate([*held, mon(16, (0, 2), dvs=RAREST)], hunt)[-1])


FAMILIES = {7: (8,), 8: (9,), 16: (17,), 43: (44,), 44: (45, 182), 133: (134, 135, 196), 147: (148,)}
SPECIES = (7, 8, 9, 16, 17, 19, 43, 44, 45, 182, 133, 134, 135, 196, pcvalue.UNOWN, 147, 148)


def random_pc(seed):
    """(entries, the Inputs a release reads them with), covering every kind of row."""
    rng = random.Random(seed)
    # Some species are not held, so a copy of a later stage changes what its earlier stages keep.
    present = rng.sample(SPECIES, rng.randint(3, 10))
    entries = []
    for index in range(rng.randint(20, 70)):
        dex = rng.choice(present)
        dvs = rng.choice([(), PLAIN, SHINY, tuple(rng.randrange(16) for _ in range(5))])
        entries.append(Entry(None if index < 6 else divmod(index, 20), pcvalue.group(dex, dvs), f'#{dex}',
                             rng.randint(2, 100), rng.randrange(10 ** 6), dvs, (rng.choice([0, 0, 70000]),) * 5,
                             egg=rng.random() < 0.05, origin=rng.choice(['caught', 'caught', 'gift', 'legendary', 'traded']),
                             locked=rng.random() < 0.05, role=rng.random() < 0.05, stock=rng.random() < 0.15,
                             requested=rng.choice(['', '', '', 'release', LAST_COPY]), trade=rng.random() < 0.1))
    boxed = [entry for entry in entries if entry.slot and len(entry.dvs) == 5]
    return entries, Inputs(
        demand={7: 1, pcvalue.UNOWN: 1, 133: 2, 147: 1}, focus=frozenset({16, 147}), wishes=Counter({7: 1, 133: 2}),
        favor=rng.choice([None, 'shiny', 'dvs']), team=frozenset((entry.dex, entry.dvs) for entry in boxed[:2]),
        rarity=lambda dex, dvs: (dex * 31 + sum(value * 7 ** place for place, value in enumerate(dvs))) % 997 / 1000 + 0.001,
        evolutions=FAMILIES, owned=frozenset(rng.sample(SPECIES, rng.randint(0, 4))))


@pytest.mark.parametrize('seed', range(12))
def test_one_more_copy_is_rated_as_rating_the_whole_pc_again(seed):
    import copy
    entries, inputs = random_pc(seed)
    base = rate(entries, inputs)
    before = copy.deepcopy(list(base))
    phantoms = [pcvalue.incoming(dex, f'#{dex}', 5, dvs=dvs, gift=dex == 133)
                for dex in (*SPECIES, 150) for dvs in ((), pcvalue.WORST_WILD, SHINY)]
    asks = [(phantom,) for phantom in phantoms] + [(replace(phantom, egg=True),) for phantom in phantoms[::3]]
    asks += [tuple(random.Random(seed + 100 * count).sample(phantoms, count)) for count in (2, 3, 8)]
    asks.append((phantoms[0], replace(phantoms[3], egg=True), phantoms[6]))
    for extra in asks:
        short, full = base.adding(extra), rate([*entries, *extra], inputs)
        assert list(short) == list(full)
        assert (short.copies, short.held, short.fullest, short.unrated) == (full.copies, full.held, full.fullest, full.unrated)
        assert short.inputs is full.inputs
        assert [short.needed(each) for each in range(1, 252)] == [full.needed(each) for each in range(1, 252)]
    # The short way shares the base's rows and must write none of them.
    assert list(base) == before


@pytest.mark.parametrize('seed', range(12))
def test_a_changed_pc_is_rated_as_a_new_one(seed):
    import copy
    from dataclasses import fields
    entries, inputs = random_pc(seed)
    other, wanted = random_pc(seed + 100)
    last = rate(entries, inputs)
    before = copy.deepcopy(list(last))
    boxed = next(index for index, entry in enumerate(entries) if entry.slot)
    changed = [entries[:-1], entries[1:], [*entries, pcvalue.incoming(7, '#7', 5, dvs=SHINY)], entries[::-1], other, [],
               [*entries[:boxed], replace(entries[boxed], level=101), *entries[boxed + 1:]],
               [*entries[:boxed], replace(entries[boxed], egg=not entries[boxed].egg), *entries[boxed + 1:]]]
    asks = [(rows, inputs) for rows in (entries, *changed)]
    # Each input on its own, then the PC and every input at once.
    asks += [(entries, replace(inputs, **{each.name: getattr(wanted, each.name)})) for each in fields(Inputs)]
    asks += [(entries, replace(inputs, demand={8: 2})), (entries, replace(inputs, focus=frozenset({7, 19}))),
             (entries, replace(inputs, wishes=Counter({16: 1}))), (entries, replace(inputs, evolutions={})),
             (entries, replace(inputs, owned=None)), (other, wanted)]
    for rows, asked in asks:
        again, new = rate(rows, asked, last), rate(rows, asked)
        assert list(again) == list(new) and again.inputs is asked
        assert (again.copies, again.held, again.unrated) == (new.copies, new.held, new.unrated)
        assert [again.needed(each) for each in range(1, 252)] == [new.needed(each) for each in range(1, 252)]
        assert all(row.entry is entry for row, entry in zip(again, rows) if entry.slot)
    assert list(last) == before


def test_one_box_change_rates_one_species_again(monkeypatch):
    held = [mon(dex, (dex // 20, dex % 20), record=object()) for dex in range(1, 200)]
    last = rate(held)
    rated, work = [], pcvalue._rate
    monkeypatch.setattr(pcvalue, '_rate', lambda entries, *args: rated.append(list(entries)) or work(entries, *args))
    caught = mon(60, (10, 0), level=30)
    after = rate([*held, caught], last=last)
    assert rated == [[held[59], caught]] and after[59].reason != last[59].reason
    # A held item is no part of the value, but the rows hand out the Pokémon as it is now (Entry.record).
    rated.clear()
    item = replace(held[4], record=object())
    assert rate([*held[:4], item, *held[5:]], last=last)[4].entry.record is item.record
    assert rated == [[item]]


def test_a_pc_that_could_not_be_rated_is_rated_whole_once_it_can():
    from pokesim.rarity import RatingUnavailable

    readable = []

    def rarity(dex, dvs):
        if not readable:
            raise RatingUnavailable('The cartridge could not be read.')
        return pcvalue.generic(dex, dvs)
    held, inputs = [mon(16, (0, 0)), mon(16, (0, 1)), mon(17, (0, 2))], Inputs(rarity=rarity)
    marked = rate(held, inputs)
    readable.append(True)
    whole = rate(held, inputs)
    assert marked.unrated and list(rate(held, inputs, marked)) == list(whole) != list(marked)
    readable.clear()
    assert list(rate(held, Inputs(rarity=lambda dex, dvs: rarity(dex, dvs)), whole)) == list(marked)


def test_a_hunt_scan_reads_the_whole_pc_once_and_not_once_per_species(monkeypatch):
    # A hunt weighs dozens of species against one rating.
    base = rate([mon(dex, (dex // 20, dex % 20)) for dex in range(1, 200)])
    phantoms = [pcvalue.incoming(dex, f'#{dex}', 5, dvs=pcvalue.WORST_WILD) for dex in (16, 60, 120)]
    base.adding(phantoms[:1])
    read = []
    monkeypatch.setattr(Entry, 'dex', property(lambda entry: read.append(entry) or entry.group[0]))
    for phantom in phantoms[1:]:
        read.clear()
        base.adding([phantom])
        assert len(read) < 20


def test_the_next_rating_takes_over_an_added_copys_answer_only_while_nothing_it_read_changed(monkeypatch):
    held, rarity = [mon(16, (0, 0)), mon(16, (0, 1), dvs=PLAIN), mon(60, (0, 2))], pcvalue.generic
    asked = []
    plain = pcvalue._rate
    monkeypatch.setattr(pcvalue, '_rate', lambda entries, *args: asked.append(entries) or plain(entries, *args))
    phantom = pcvalue.incoming(16, '#16', 5, dvs=pcvalue.WORST_WILD)
    first = rate(held, Inputs(rarity=rarity))
    first.adding((phantom,))
    changes = {'nothing': (held, {}, phantom, 0), 'another species': ([*held, mon(60, (0, 3))], {}, phantom, 0),
               'its own copies': ([held[0], held[2]], {}, phantom, 1), 'the wish': (held, {'demand': {16: 2}}, phantom, 1),
               'the party': (held, {'team': frozenset({(16, PLAIN)})}, phantom, 1),
               'the room': (held, {'no_place': True}, phantom, 1),
               'a trade': (held, {}, replace(phantom, role=True), 1)}
    for what, (rows, inputs, extra, again) in changes.items():
        base = rate(rows, Inputs(rarity=rarity, **inputs), first)
        asked.clear()
        found = base.adding((extra,))
        assert len(asked) == again, what
        assert list(found) == list(rate([*rows, extra], base.inputs)), what
        rate(held, Inputs(rarity=rarity), first).adding((phantom,))


def test_the_owners_requests_are_found_without_ranking_the_rest(monkeypatch):
    # Every catch test counts them, and a PC holds hundreds of copies and seldom a request.
    base = rate([mon(16, (0, place), requested='release' if place in (3, 7) else '') for place in range(20)])
    expected = [row for row in queue(base) if row.entry.requested]
    ranked = []
    rank = pcvalue._rank
    monkeypatch.setattr(pcvalue, '_rank', lambda row: ranked.append(row) or rank(row))
    assert pcvalue.requested(base) == expected and len(expected) == 2
    assert len(ranked) == 2


def test_one_more_copy_marks_every_row_when_the_pc_cannot_be_rated():
    from pokesim.rarity import RatingUnavailable

    def unreadable(dex, dvs):
        raise RatingUnavailable('The cartridge could not be read.')
    table = Inputs(rarity=unreadable)
    unknown = [mon(16, (0, 0), dvs=()), mon(16, (0, 1), dvs=()), mon(17, (0, 2), dvs=())]
    known = [mon(16, (0, 0)), mon(17, (0, 1))]
    for held, dvs in ((unknown, PLAIN), (known, ()), (known, PLAIN)):
        phantom = pcvalue.incoming(16, '#16', 5, dvs=dvs)
        assert list(rate(held, table).adding((phantom,))) == list(rate([*held, phantom], table))


def test_the_last_slot_takes_a_copy_twice_as_rare_while_the_pc_still_needs_copies():
    # The last free slot takes only an upgrade: a shiny, or a copy twice as rare as the rarest held.
    held = [mon(16, (0, 0), dvs=HELD)]
    short = Inputs(rarity=lambda dex, dvs: {**TAILS, SHINY: 0.25}.get(tuple(dvs)), demand={16: 1})
    assert judge(mon(16, (-1, 0), dvs=RAREST), held, short, room=1).keep
    assert judge(mon(16, (-1, 0), dvs=SHINY), held, short, room=1).keep
    assert judge(mon(16, (-1, 0), dvs=RARER), held, short, room=1).reason == 'Upgrade slot only'
    assert judge(mon(16, (-1, 0), dvs=RARER), held, short, room=2).keep


def test_a_full_box_of_locked_mons_parks_the_producer():
    locked = [mon(dex, (0, dex), locked=True) for dex in range(20, 40)]
    found = judge(mon(20, (-1, 0), dvs=RAREST), locked, TABLE, room=0)
    assert not found.keep and found.reason == pcvalue.FULL_LOCKED
    assert judge(mon(20, (-1, 0), dvs=SHINY), locked, TABLE, room=1).reason != pcvalue.FULL_LOCKED
    assert judge(mon(20, (-1, 0)), [*locked, mon(21, (1, 0))], TABLE, room=0).reason != pcvalue.FULL_LOCKED
    text = pcvalue.full_alert([20, 0], waiting=['Mew', ''])
    assert text == f'{pcvalue.DEADLOCK} 2 boxes hold 20 Pokémon. Waiting for room: Mew.'


def test_training_is_worth_it_up_to_ten_battles_a_level():
    assert pcvalue.trains(None) and pcvalue.trains(pcvalue.TRAINING_BATTLES)
    assert not pcvalue.trains(pcvalue.TRAINING_BATTLES + 1)


def test_a_fresh_rare_copy_stays_and_the_common_one_goes():
    old, older = mon(16, (0, 0), level=50, dvs=HELD), mon(16, (0, 1), level=40, dvs=(0, 2, 2, 2, 2))
    fresh = mon(16, (0, 2), level=5, dvs=RAREST)
    assert judge(fresh, [old, older], TABLE).keep
    rated = {row.entry: row for row in rate([old, older, fresh], TABLE)}
    assert rated[fresh].reason == 'Best copy'
    assert [row.entry for row in queue(rated.values())] == [older, old]
    assert [row.entry for row in pcvalue.releases(list(rated.values()), 1)] == [older]


def test_the_release_a_catch_adds_is_never_rarer_than_the_catch():
    # The releases before the needed-th go whatever is caught, so only the one the catch adds is held to it.
    rng = random.Random(11)
    caught = pushed = 0
    for _ in range(600):
        rows = [mon(rng.choice((16, 19, 25)), (index // 20, index % 20), rng.randrange(2, 101),
                    tuple(rng.randrange(16) for _ in range(5)), origin=rng.choice(('caught', 'gift', 'traded')))
                for index in range(rng.randrange(1, 25))]
        candidate = mon(rng.choice((16, 19, 25)), (9, 0), 5, tuple(rng.randrange(16) for _ in range(5)))
        needed, active = rng.randrange(1, 11), rng.choice((0, 1, None))
        found = pcvalue.verdict(rate([*rows, candidate]), needed=needed, active_box=active)
        if not found.keep or found.reason != 'Rarer':
            continue
        caught += 1
        rated = rate([*rows, candidate])
        chosen = pcvalue.releases(rated, needed, active)
        assert rated[-1] not in chosen
        added = pcvalue.added_release(rated, needed, active)
        if added is not None:
            pushed += 1
            assert added in chosen and added.rarity >= found.rarity
    assert caught > 20 and pushed > 20


@pytest.mark.parametrize('rare, common', [
    ((88, (14, 1, 7, 5, 2), 0.7048), (19, (5, 5, 5, 5, 5), 0.7895)),
    ((69, (5, 0, 7, 4, 11), 0.6410), (1, (6, 6, 6, 6, 6), 0.7146)),
])
def test_the_most_common_spare_goes_first_across_species_and_boxes(rare, common):
    tails = {dvs: tail for _, dvs, tail in (rare, common)}
    inputs = Inputs(rarity=lambda dex, dvs: tails.get(tuple(dvs), 0.05))
    rows = [mon(rare[0], (0, 0), level=50, dvs=(15,) * 5), mon(rare[0], (0, 1), dvs=rare[1]),
            mon(common[0], (1, 0), level=50, dvs=(15,) * 5), mon(common[0], (1, 1), dvs=common[1])]
    rated = rate(rows, inputs)
    for active in (0, 1, None):
        assert [row.entry.dvs for row in pcvalue.releases(rated, 1, active)] == [common[1]]
    # Only copies exactly as common choose by box.
    tails[rare[1]] = common[2]
    tied = rate(rows, inputs)
    assert [row.entry.slot for row in pcvalue.releases(tied, 1, 0)] == [(0, 1)]
    assert [row.entry.slot for row in pcvalue.releases(tied, 1, 1)] == [(1, 1)]


def test_a_traded_common_copy_outlasts_a_rarer_own_spare():
    # A stranger's trade cannot be traded back, so its points keep it over a copy rare enough to score less.
    tails = {(1, 1, 1, 1, 1): 0.9, (2, 2, 2, 2, 2): 0.5}
    inputs = Inputs(rarity=lambda dex, dvs: tails.get(tuple(dvs), 0.05))
    traded = mon(19, (0, 1), dvs=(1, 1, 1, 1, 1), origin='traded')
    own = mon(16, (1, 1), dvs=(2, 2, 2, 2, 2))
    rated = rate([mon(16, (1, 0), dvs=(15,) * 5), own, mon(19, (0, 0), dvs=(15,) * 5), traded], inputs)
    assert [row.entry for row in pcvalue.releases(rated, 1, 0)] == [own]


def test_a_catch_is_refused_when_its_visit_would_release_it_or_a_rarer_copy():
    rare, common = (0, 14, 14, 14, 14), (0, 2, 2, 2, 2)
    better = mon(19, (9, 0), 5, dvs=(0, 12, 12, 12, 12))
    alone = [mon(19, (0, 0), dvs=common)]
    visit = lambda held, needed=0: pcvalue.verdict(rate([*held, better]), needed=needed)  # noqa: E731
    assert visit(alone, 1).keep
    # A rarer Pidgey is the only spare a visit for two can take beside the old Rattata.
    pidgeys = [mon(16, (0, 0), dvs=(0, 15, 15, 15, 15)), mon(16, (0, 1), 30, dvs=rare)]
    held = [*pidgeys, mon(19, (0, 2), dvs=common)]
    assert visit(held, 1).keep
    refused = visit(held, 2)
    assert not refused.keep and refused.reason == 'Pushes out a rarer copy'
    assert visit(held).keep and judge(better, held).keep
    from pokesim.planning.ledger import BOX_RESERVE
    assert judge(better, alone, headroom=BOX_RESERVE).replaces == (alone[0],)


def test_a_trades_give_is_kept_whatever_rarer_copy_its_visit_releases():
    # A ready trade's give is handed over at once, so the release its visit adds pays for what the trade brings.
    rare, common = (0, 14, 14, 14, 14), (0, 2, 2, 2, 2)
    pidgeys = [mon(16, (0, 0), dvs=(0, 15, 15, 15, 15)), mon(16, (0, 1), 30, dvs=rare)]
    held = [*pidgeys, mon(19, (0, 2), dvs=common)]
    plain = mon(19, (9, 0), 5, dvs=(0, 0, 0, 0, 0))
    assert not pcvalue.verdict(rate([*held, plain]), needed=2).keep
    rows = rate([*held, mon(19, (9, 0), 5, dvs=(0, 0, 0, 0, 0), role=True)])
    found = pcvalue.verdict(rows, needed=2)
    assert found.keep and found.reason == 'Plan role'
    assert pcvalue.release_bar(rows, 2) is None


def test_the_release_bar_is_the_rarest_copy_the_catch_visit_would_take():
    rare, common = (0, 14, 14, 14, 14), (0, 2, 2, 2, 2)
    pidgeys = [mon(16, (0, 0), dvs=(0, 15, 15, 15, 15)), mon(16, (0, 1), 30, dvs=rare)]
    rows = rate([*pidgeys, mon(19, (0, 2), dvs=common), mon(19, (9, 0), 5, dvs=(0, 12, 12, 12, 12))])
    assert pcvalue.release_bar(rows, 0) is None
    # A visit for one takes the old Rattata, and one for two the rarer Pidgey too.
    assert pcvalue.release_bar(rows, 1) == rows[2].rarity
    assert pcvalue.release_bar(rows, 2) == rows[1].rarity < rows[2].rarity


def added_release_pc():
    """A PC whose visit for two takes a spare Pidgey rarer than the new Rattata first, then the old Rattata,
    kept for trade and commoner than the new one, as the second: the one release the catch adds."""
    tails = {(1,) * 5: 0.01, (3,) * 5: 0.5, (5,) * 5: 0.05, (6,) * 5: 0.001}
    inputs = Inputs(rarity=lambda dex, dvs: tails.get(tuple(dvs), 0.9), demand={19: 1})
    held = [mon(16, (0, 0), dvs=(6,) * 5), mon(16, (0, 1), 30, dvs=(1,) * 5), mon(19, (0, 2), dvs=(3,) * 5)]
    rows = rate([*held, mon(19, (9, 0), 5, dvs=(5,) * 5)], inputs)
    assert [row.entry.slot for row in pcvalue.releases(rows, 2)] == [(0, 1), (0, 2)]
    assert rows[1].rarity < rows[-1].rarity < rows[2].rarity
    return rows


def test_pushes_out_charges_only_the_release_the_catch_adds():
    rows = added_release_pc()
    # The spare Pidgey goes first whatever is caught. Only the needed-th release, the old Rattata, is the
    # catch's own, and it is commoner than the new copy.
    assert not pcvalue.pushes_out(rows, 2)
    assert pcvalue.verdict(rows, needed=2).keep
    # A visit for one takes only the rarer spare, and that is the catch's own release.
    assert pcvalue.pushes_out(rows, 1)


def test_the_release_bar_is_the_release_the_catch_adds():
    rows = added_release_pc()
    assert pcvalue.release_bar(rows, 2) == rows[2].rarity
    assert pcvalue.release_bar(rows, 1) == rows[1].rarity


@pytest.mark.parametrize('ask', [pcvalue.pushes_out, pcvalue.release_bar, pcvalue.added_release])
def test_a_catch_question_goes_through_the_pc_once(monkeypatch, ask):
    rows, asked = added_release_pc(), []
    may_go = pcvalue.may_go
    monkeypatch.setattr(pcvalue, 'may_go', lambda row: asked.append(row.entry.slot) or may_go(row))
    ask(rows, 2)
    assert asked == [row.entry.slot for row in rows]


@pytest.mark.parametrize('seed', range(6))
def test_the_added_release_is_the_one_a_visit_for_one_less_leaves(seed):
    rows = rate(*random_pc(seed))
    counts = set()
    for needed in range(-1, len(rows) + 2):
        for active in (0, 1, None):
            chosen = pcvalue.releases(rows, needed, active)
            before = pcvalue.releases(rows, len(chosen) - 1, active)
            left = [row for row in chosen if not any(row is other for other in before)]
            assert left == [row for row in [pcvalue.added_release(rows, needed, active)] if row]
            counts.add(len(left))
    assert counts == {0, 1}


def spare_pc(count, tail=0.5, first=0.5, **fields):
    """Rows of a PC with a best copy and one plain spare of ``count`` species, the first spare of rarity ``first`` and the
    others of ``tail``, beside one Rattata, and a new Rattata twice as rare as that one."""
    tails = {(1,) * 5: first, (2,) * 5: tail, (3,) * 5: 0.9, (4,) * 5: 0.3}
    inputs = Inputs(rarity=lambda dex, dvs: tails.get(tuple(dvs), 0.01))
    held = [entry for index in range(count) for entry in (
        mon(30 + index, (0, 2 * index), dvs=(15,) * 5),
        mon(30 + index, (0, 2 * index + 1), dvs=(2 if index else 1,) * 5, **fields))]
    return [*held, mon(19, (1, 0), dvs=(3,) * 5)], mon(19, (9, 0), 5, dvs=(4,) * 5), inputs


def test_a_catch_visit_takes_what_the_visit_itself_takes():
    from pokesim.planning.ledger import BOX_REFILL, BOX_RESERVE
    stock, new, inputs = spare_pc(pcvalue.TRADE_STOCK)
    rows = rate([*stock, new], inputs)
    assert pcvalue.visit_takes(rows, BOX_RESERVE + 1) == 0
    # Of the trade stock only what the reserve lacks goes.
    for headroom in range(2, BOX_RESERVE + 1):
        taken = pcvalue.visit_takes(rows, headroom)
        assert taken == len(pcvalue.visit(rows, headroom - 1)) <= BOX_RESERVE + 1 - headroom
    # Every request goes.
    asked, new, inputs = spare_pc(BOX_REFILL + 2, requested='release')
    rows = rate([*asked, new], inputs)
    assert pcvalue.visit_takes(rows, BOX_RESERVE + 1) == 0
    assert pcvalue.visit_takes(rows, BOX_RESERVE) == BOX_REFILL + 2


def test_a_catch_at_the_reserve_is_not_charged_for_the_trade_stock_that_stays():
    """The next visit takes one of the stock. The rarer ones after it stay, so they are no reason to run."""
    from pokesim.planning.ledger import BOX_RESERVE
    # With the old Rattata they are the whole stock.
    held, new, inputs = spare_pc(pcvalue.TRADE_STOCK - 1, tail=0.05)
    found = judge(new, held, inputs, headroom=BOX_RESERVE, room=BOX_RESERVE)
    assert found.keep and found.replaces == (held[-1],)


def test_the_only_copy_of_a_species_may_cost_a_rarer_spare():
    held, new, inputs = spare_pc(pcvalue.TRADE_STOCK, tail=0.05, first=0.05)
    alone = [entry for entry in held if entry.dex != 19]
    for room in (2, 3, 4, 5):
        found = judge(new, alone, inputs, headroom=room, room=room)
        assert found.keep and found.reason == 'Only copy' and found.replaces
        assert pcvalue.release_bar(rate([*alone, new], inputs), 1) is None
    # The last place is for a swap.
    assert not judge(new, alone, inputs, headroom=1, room=1).keep


@pytest.mark.parametrize('second, hard', [
    (dict(dvs=SHINY), {}), (dict(dvs=(5,) * 5), {155: 2}), (dict(dvs=(5,) * 5, origin='gift'), {}),
    (dict(dvs=(5,) * 5, origin='reward'), {})], ids=['shiny', 'starter', 'gift', 'reward'])
def test_a_common_species_held_nowhere_never_costs_a_shiny_or_a_copy_hard_to_replace(second, hard):
    """A full PC is where the plain ones are used up, so the next to go is one of these."""
    tails = {(4,) * 5: 0.3, (15,) * 5: 1e-4, (5,) * 5: 0.05}
    inputs = Inputs(rarity=lambda dex, dvs: tails.get(tuple(dvs), 1e-3), hard=hard)
    first = dict(second, dvs=SHINY if second['dvs'] == SHINY else (15,) * 5)
    held = [mon(155, (0, 0), level=100, **first), mon(155, (0, 1), **second)]
    new = mon(19, (9, 0), 5, dvs=(4,) * 5)
    rows = rate([*held, new], inputs)
    assert [row.entry for row in pcvalue.releases(rows, 1)] == [held[1]] and rows[-1].reason == 'Only copy'
    for room in (2, 3, 4, 5):
        found = judge(new, held, inputs, headroom=room, room=room)
        assert not found.keep and found.reason == pcvalue.PUSHES_OUT
    assert pcvalue.release_bar(rows, 1) == rows[1].rarity
    # With a plain spare to go instead it is caught.
    plain = [mon(16, (0, 2), dvs=(15,) * 5), mon(16, (0, 3), dvs=(5,) * 5)]
    found = judge(new, [*held, *plain], inputs, headroom=5, room=5)
    assert found.keep and found.replaces == (plain[1],)


# Every boxed Pokémon is the only copy of its species, so nothing may go.
ONLY_COPIES = [mon(16, (0, 0), dvs=HELD), *(mon(dex, (0, dex)) for dex in range(20, 38))]


def test_the_last_slot_takes_an_upgrade_even_when_every_boxed_copy_is_the_only_one():
    reserve = pcvalue.UPGRADE_RESERVE
    rows = rate([*ONLY_COPIES, mon(16, (-1, 0), dvs=RAREST)], TABLE)
    assert pcvalue.deadlocked(rate(ONLY_COPIES, TABLE), 0) and pcvalue.upgrade(rows)
    assert pcvalue.worth(rows, headroom=reserve, room=reserve).keep
    assert [row.entry for row in pcvalue.releases(rows, 1)] == [ONLY_COPIES[0]]
    assert not pcvalue.worth(rate([*ONLY_COPIES, mon(16, (-1, 0), dvs=RARER)], TABLE), room=reserve).keep
    trained = Entry(**{**vars(ONLY_COPIES[0]), 'level': 30, 'stat_exp': (30000,) * 5})
    assert not pcvalue.worth(rate([trained, *ONLY_COPIES[1:], mon(16, (-1, 0), dvs=RAREST)], TABLE), room=reserve).keep


def test_only_an_upgrade_may_take_the_reserved_slot():
    needed = Inputs(demand={16: 2}, rarity=TABLE.rarity)
    rows = rate([*ONLY_COPIES, mon(16, (-1, 0), dvs=(0, 2, 2, 2, 2))], needed)
    assert pcvalue.worth(rows).keep and pcvalue.worth(rows, room=pcvalue.UPGRADE_RESERVE + 1).keep
    assert not pcvalue.worth(rows, room=pcvalue.UPGRADE_RESERVE).keep


AT_100 = 1059860


def test_levels_are_worth_it_only_for_a_copy_the_pc_keeps_at_every_stage_ahead():
    young, best = mon(16, (0, 0)), mon(18, (0, 1), level=100, dvs=(15,) * 5)
    # With no copy of the later stages held, the raised copy is their floor.
    assert pcvalue.worth_levels(rate([young], TABLE), young, [17, 18], False, AT_100)
    # The only copy of its stage becomes a spare under the better one held at the last stage.
    rows = rate([young, best], TABLE)
    assert rows[0].status == 'floor'
    assert not pcvalue.worth_levels(rows, young, [17, 18], False, AT_100)
    assert pcvalue.worth_levels(rows, young, [17], False, AT_100)
    assert not pcvalue.worth_levels(rows, young, [18, 17], False, AT_100)
    assert pcvalue.worth_levels(rows, young, [17, 18], True, AT_100)
    kept = mon(16, (0, 0), locked=True)
    assert pcvalue.worth_levels(rate([kept, best], TABLE), kept, [17, 18], False, AT_100)


@pytest.mark.parametrize('level,experience,worth', [(45, 91125, True), (100, AT_100, False)])
def test_an_equal_copy_is_beaten_by_levels_only_below_level_100(level, experience, worth):
    # The two copies tie on everything but the levels the training would add.
    young = mon(18, (0, 0), level=35, experience=42875)
    twin = mon(18, (0, 1), level=level, experience=experience, locked=True)
    assert pcvalue.worth_levels(rate([young, twin], TABLE), young, [18], False, AT_100) is worth


def test_a_copy_kept_only_for_its_training_is_not_worth_more_levels():
    # The more trained copy takes the species' one Trained floor. The other goes once the spares are gone.
    young = mon(16, (0, 0))
    worked = Entry(**{**vars(young), 'stat_exp': (30000,) * 5})
    best = Entry(**{**vars(mon(18, (0, 1), level=100, dvs=(15,) * 5)), 'stat_exp': (60000,) * 5})
    at_last_stage = rate([Entry(**{**vars(worked), 'group': (18, 0)}), best], TABLE)[0]
    assert (at_last_stage.status, at_last_stage.reason) == ('kept', 'Trained')
    assert not pcvalue.worth_levels(rate([worked, best], TABLE), worked, [18], False, AT_100)


def test_a_pc_that_could_not_be_rated_stops_no_training():
    young = mon(16, (0, 0))
    rows = rate([young, mon(18, (0, 1), dvs=(15,) * 5)], TABLE)
    rows.unrated = True
    assert pcvalue.worth_levels(rows, young, [18], False, AT_100)


SPARE_HELD, ARRIVAL_HELD = mon(16, (0, 40), dvs=(0, 2, 2, 2, 2)), mon(16, (0, 40), dvs=(0, 2, 2, 2, 2), friend=1)


@pytest.mark.parametrize('room, extra, last, home, shut, shut_entry, shut_shiny', [
    (None, [], False, True, False, False, False),
    (2, [], False, True, False, False, False),
    (1, [], True, True, True, False, True),
    (1, [ARRIVAL_HELD], True, True, True, False, False),
    (1, [SPARE_HELD], True, True, False, False, False),
    (0, [], True, False, True, True, True),
    (0, [ARRIVAL_HELD], True, False, True, True, True),
    (0, [SPARE_HELD], True, False, False, False, False),
])
def test_the_rule_for_the_last_free_place_of_all_six_games(room, extra, last, home, shut, shut_entry, shut_shiny):
    rated = lambda: rate([*ONLY_COPIES, *extra], TABLE)  # noqa: E731
    assert (pcvalue.last_place(room), pcvalue.comes_home(room)) == (last, home)
    assert (pcvalue.full(room, rated), pcvalue.full(room, rated, True), pcvalue.shiny_full(room, rated)) == (
        shut, shut_entry, shut_shiny)


def test_the_pc_is_rated_for_a_catch_only_at_the_last_place():
    asked = []

    def added():
        asked.append(1)
        return rate([*ONLY_COPIES, mon(99, (-1, 0))], TABLE)
    assert pcvalue.takes_reserve(None, added, False) and pcvalue.takes_reserve(2, added, False) and not asked
    assert pcvalue.takes_reserve(1, added, True) and not pcvalue.takes_reserve(1, added, False) and len(asked) == 2


def test_only_a_missing_entry_takes_the_last_slot_when_no_release_can_follow():
    reserve = pcvalue.UPGRADE_RESERVE
    rows = rate([*ONLY_COPIES, mon(99, (-1, 0))], TABLE)
    assert pcvalue.reserve_allows(rows, reserve, missing=True) and not pcvalue.reserve_allows(rows, 0, missing=True)
    assert pcvalue.worth(rows, missing=True, headroom=reserve, room=reserve).keep
    # A catch with its own rule, such as a field move's carrier, waits until something may go.
    assert not pcvalue.reserve_allows(rows, reserve, own_rule=True)
    assert pcvalue.reserve_allows(rows, reserve + 1, own_rule=True)
    # A shiny met by chance is always kept.
    assert pcvalue.reserve_allows(rate([*ONLY_COPIES, mon(99, (-1, 0), dvs=SHINY)], TABLE), reserve)
    assert pcvalue.boxes_full(True, reserve) and not pcvalue.boxes_full(True, reserve + 1)
    spare = rate([*ONLY_COPIES, mon(16, (0, 40), dvs=(0, 2, 2, 2, 2)), mon(99, (-1, 0))], TABLE)
    assert pcvalue.reserve_allows(spare, reserve, own_rule=True)
