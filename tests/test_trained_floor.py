"""Only the trained copy of a species with the highest level, and a trained shiny that nothing covers or an event
Pokémon, is a Trained floor. Another trained copy goes first when it is covered (test_covered_release.py) and else
after every spare, so a PC full of them is not a deadlock."""
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

from full_red_pc import entries
from pokecore.dvs import is_shiny
from pokesim import pcvalue
from pokesim.investment import dex_rarity
from pokesim.pcvalue import Entry, Inputs, queue, rate
from pokesim.planning.ledger import BOX_REFILL, box_wanted
from pokesim.policies.team import evolutions
from pokesim.store import Store
from test_release_origins import stored
from test_release_origins import snapshot as gen1_snapshot

PLAIN, SHINY, BEST = (8, 8, 8, 8, 8), (10, 10, 10, 10, 10), (15, 15, 15, 15, 15)


def red():
    return Inputs(rarity=dex_rarity, evolutions=evolutions(), owned=frozenset(range(1, 152)))


def trainee(dex, slot, stat_exp, dvs=PLAIN, experience=125000, **fields):
    return Entry(slot, (dex, 0), f'#{dex}', 50, experience, dvs, (stat_exp, 0, 0, 0, 0), **fields)


def trained(row):
    return sum(row.entry.stat_exp) >= pcvalue.TRAINED_STAT_EXP


def test_the_full_red_pc_frees_its_extra_trained_copies():
    rated = rate(entries(), red())
    line = queue(rated)
    assert not pcvalue.deadlocked(rated, 0)
    assert len(line) == 43 and Counter(row.entry.dex for row in line)[141] == 21
    # The others are level 100 doubles and one best copy that a higher one matches in rarity.
    assert Counter(row.reason for row in line) == {'Trained': 39, 'Level 100': 3, 'Best copy': 1}
    # A level 100 one goes only when another covers it.
    assert all(row.covered for row in line if row.entry.level == 100)
    assert not any(is_shiny({'dvs': list(row.entry.dvs)}) or row.entry.origin == 'legendary' for row in line)
    for dex in {row.entry.dex for row in line}:
        top = max((row for row in rated if row.entry.dex == dex and trained(row)),
                  key=lambda row: (row.entry.level, sum(row.entry.stat_exp), row.entry.experience))
        assert top.status == 'floor'
    assert all(row.status == 'floor' or row.covered for row in rated if row.reason in ('Only copy', 'Best copy', 'Rarest copy'))


def test_a_pc_visit_frees_the_full_red_pc_to_its_refill_mark():
    # The visit Gen I starts with no slot free, as policies/team.py asks for it.
    chosen = pcvalue.releases(rate(entries(), red()), box_wanted(0, True))
    assert len(chosen) == BOX_REFILL and all(row.covered and row.entry.level < 100 for row in chosen)


def test_one_trained_copy_of_a_species_stays_and_the_others_go_after_every_spare():
    # The extra one is a little rarer than the top one, so nothing covers it.
    best, top, extra = (replace(trainee(141, (0, 0), 0, BEST), level=40), trainee(141, (0, 1), 300000),
                        trainee(141, (0, 2), 150000, (8, 8, 8, 8, 9)))
    # A shiny best copy, a plain trained copy and a trained shiny that covers the first one.
    shiny, plain, trained_shiny = (trainee(25, (0, 3), 0, SHINY, 200000), replace(trainee(25, (0, 4), 300000), level=60),
                                   trainee(25, (0, 5), 150000, SHINY))
    # Every copy an event Pokémon, so each one's training keeps it.
    event = [trainee(144, (1, index), 300000 - 50000 * index, origin='legendary') for index in range(3)]
    # The party holds the most trained Charizard, which covers the boxed one.
    party, boxed = trainee(6, None, 300000), trainee(6, (1, 3), 150000)
    # A gift spare is hard to replace, so without a level 100 it goes last.
    gift, spare = trainee(16, (1, 4), 0, BEST, origin='gift'), trainee(16, (1, 5), 0, origin='gift')
    rows = [best, top, extra, shiny, plain, trained_shiny, *event, party, boxed, gift, spare]
    rated = {row.entry: row for row in rate(rows)}
    assert (rated[top].status, rated[top].reason) == ('floor', 'Trained')
    assert (rated[extra].status, rated[extra].reason) == ('kept', 'Trained')
    assert rated[plain].reason == 'Trained' and rated[trained_shiny].status == 'floor'
    assert all(rated[copy].status == 'floor' for copy in event)
    assert rated[boxed].covered and not rated[extra].covered
    assert rated[spare].score > rated[extra].score
    assert [row.entry for row in queue(rated.values())] == [boxed, extra, shiny, spare]


def graded(dex, copies, **inputs):
    """{copy: its rating} for ``copies`` of one species, each with the rarity it is listed with."""
    shares = {copy.dvs: share for copy, share in copies}
    return {row.entry: row for row in rate([copy for copy, _ in copies],
                                           Inputs(rarity=lambda _, dvs: shares[tuple(dvs)], **inputs))}


def leveled(level, slot, stat_exp, dvs=PLAIN, **fields):
    return replace(trainee(169, slot, stat_exp, dvs, **fields), level=level)


def test_a_level_100_stays_beside_a_rarer_level_71_and_trained_shinies():
    # Live Gold and its shinies at 70 to 93.
    top = leveled(100, (0, 0), 200000, (9, 8, 8, 8, 8))
    rare = leveled(71, (0, 1), 0, BEST)
    shinies = [leveled(level, (0, attack), 400000, (0, attack, 10, 10, 10)) for level, attack in ((70, 10), (93, 11))]
    rated = graded(169, [(top, 1 / 127), (rare, 1 / 10923), *((copy, 1 / 8192) for copy in shinies)])
    assert rated[rare].reason == 'Rarest copy'
    assert (rated[top].status, rated[top].reason) == ('floor', 'Trained')
    # The shiny at 93 covers the one at 70.
    assert [row.entry for row in queue(rated.values())] == [shinies[0]]


def test_a_level_100_stays_beside_a_more_trained_level_90():
    # Live Crystal.
    top, busy = leveled(100, (0, 0), 200000, (9, 8, 8, 8, 8)), leveled(90, (0, 1), 300000, (8, 9, 8, 8, 8))
    best = leveled(20, (0, 2), 0, BEST)
    rated = graded(169, [(top, 1 / 22), (busy, 1 / 27), (best, 1 / 5000)])
    assert rated[top].status == 'floor'
    assert [row.entry for row in queue(rated.values())] == [busy]


def test_only_one_of_several_level_100_copies_is_a_trained_floor():
    best = leveled(20, (0, 9), 0, BEST)
    copies = [leveled(100, (0, index), 200000 + index, (8, 8, 8, 8, index)) for index in range(4)]
    rated = graded(169, [(best, 1 / 5000), *((copy, 1 / 20) for copy in copies)])
    assert [copy for copy in copies if rated[copy].status == 'floor'] == [copies[3]]
    assert len(queue(rated.values())) == 3


def test_an_untrained_level_100_goes_only_beside_another_that_stays():
    best = leveled(20, (0, 9), 0, BEST)
    first, second = (leveled(100, (0, index), index, (8, 8, 8, 8, index)) for index in range(2))
    trainee_90 = leveled(90, (0, 3), 300000, (8, 8, 8, 8, 3))
    rated = graded(169, [(best, 1 / 5000), (first, 1 / 20), (trainee_90, 1 / 20)])
    assert (rated[first].status, rated[first].reason) == ('floor', 'Level 100') and not pcvalue.gives(rated[first])
    # Training is no measure, so the level 100 one covers it.
    assert rated[trainee_90].covered
    rated = graded(169, [(best, 1 / 5000), (first, 1 / 20), (second, 1 / 20)])
    assert rated[second].status == 'floor' and [row.entry for row in queue(rated.values())] == [first]
    # A trained level 100 one stays for both.
    trained_100 = leveled(100, (0, 4), 200000, (8, 8, 8, 8, 4))
    rated = graded(169, [(best, 1 / 5000), (first, 1 / 20), (second, 1 / 20), (trained_100, 1 / 20)])
    assert {row.entry for row in queue(rated.values())} == {first, second}


def test_a_spare_is_not_trained_for_the_level_100_floor():
    best, spare = leveled(20, (0, 9), 0, BEST), leveled(60, (0, 0), 0)
    rated = rate([best, spare], Inputs(rarity=lambda _, dvs: 1 / 5000 if tuple(dvs) == BEST else 1 / 20))
    assert not pcvalue.worth_levels(rated, spare, (169,), False, 1000000)


def test_a_copy_on_its_way_out_does_not_let_the_last_level_100_go():
    best = leveled(20, (0, 9), 0, BEST)
    low = leveled(90, (0, 1), 300000, (8, 8, 8, 8, 1))
    for leaving in ({'trade': True, 'stock': True}, {'requested': 'release'}, {'role': True}, {'locked': True}):
        out, held = leveled(100, (0, 0), 500000, **leaving), leveled(100, (0, 2), 200000, (8, 8, 8, 8, 2))
        rated = graded(169, [(best, 1 / 5000), (out, 1 / 20), (held, 1 / 20), (low, 1 / 20)])
        assert rated[held].status == 'floor' and rated[low].covered, leaving
        # An offered level 100 is not let go either while only a lower one is sure to stay.
        rated = graded(169, [(best, 1 / 5000), (out, 1 / 20), (low, 1 / 20)])
        assert rated[out].status == rated[low].status == 'floor', leaving


def test_a_partner_in_the_day_care_is_no_copy_that_stays():
    """Neither generation rates it as held, so the level 100 one in the PC keeps its floor."""
    from pokesim.gen2.release import entries as gen2_entries
    from pokesim.policies.team import entries as gen1_entries
    from test_gen2_storage_ledger import mon
    boxed, lodger = mon(0, species=169), mon(1, species=169)
    away = SimpleNamespace(party=(), stored=(boxed,), daycare=(lodger, None))
    assert [row.record for row in gen2_entries(away, {})] == [boxed]
    one = replace(gen1_snapshot([stored(0, level=100)]), daycare=stored(1, level=100))
    assert len(gen1_entries(one)) == len(one.party) + 1


def test_the_full_notice_clears_only_when_a_slot_is_free(tmp_path):
    store = Store(tmp_path)
    frames = iter(range(1, 20 * pcvalue.FULL_WAIT, pcvalue.FULL_WAIT))
    store.clock = lambda: next(frames)
    assert not pcvalue.full_notice(store, True, 0) and pcvalue.full_notice(store, True, 0)
    # A League reload restores the policy with its flag clear while the PC is still full.
    assert not pcvalue.full_notice(store, False, 0) and not pcvalue.full_notice(store, True, 0)
    assert not pcvalue.full_notice(store, False, 1)
    assert not pcvalue.full_notice(store, True, 0) and pcvalue.full_notice(store, True, 0)


def test_a_swap_that_fills_the_last_place_for_a_moment_is_no_full_pc(tmp_path):
    """Putting one away before another is taken out filled it, and each training turn sent an alert."""
    store = Store(tmp_path)
    store.clock = lambda: frame
    for start in range(0, 10 * pcvalue.FULL_WAIT, pcvalue.FULL_WAIT):
        for frame, free in ((start, 1), (start + 60, 0), (start + 3600, 0), (start + 3660, 1)):
            assert not pcvalue.full_notice(store, not free, free)


def test_a_restored_policy_journals_the_gen1_pc_full_alert_once(tmp_path):
    from pokesim.emulator import Emulator
    policy = SimpleNamespace(pc_deadlock=True, details=lambda: {'objective': {'title': 'Catch Mew'}})
    emulator = SimpleNamespace(policy=policy, store=Store(tmp_path))
    full = gen1_snapshot([stored(0, level=60)], box_counts=(20,) * 12)
    roomy = gen1_snapshot([stored(0, level=60)], box_counts=(19,) + (20,) * 11)
    seen = []
    for turn, (flag, snap) in enumerate(((True, full), (True, full), (False, full), (True, full), (False, full),
                                         (True, roomy), (True, full), (True, full)), 1):
        policy.pc_deadlock = flag
        emulator.store.clock = lambda now=turn * pcvalue.FULL_WAIT: now
        events = []
        Emulator._release_journal(emulator, events, snap)
        seen.append([event.type for event in events])
    assert seen == [[], ['pc_full'], [], [], [], [], [], ['pc_full']]
