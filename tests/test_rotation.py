"""The kinds of the bot's own work take turns, and so do the species and places inside a kind."""
import json
from collections import Counter
from dataclasses import replace

import pytest

from pokesim.planning.jobs import BETTER, BREED, CATCH, EVOLVE, LEAD, MARATHON, SHINY, SKIP, TRAIN
from pokesim.planning.rotation import EXPLORE, HUNT_TURN, TURN, Rotation, Work, finish_rank, for_last_place


def play(rotation, works, turns):
    """The work of each of the next ``turns``, played to its end."""
    done = []
    for _ in range(turns):
        work = rotation.order(works)[0]
        rotation.begin(work)
        rotation.charge(TURN)
        done.append(work)
    return done


HUNTS = [Work(SHINY, species, species % 3) for species in range(1, 6)]
BETTERS = [Work(BETTER, species, species % 3) for species in range(1, 4)]
TRAINING = [Work(TRAIN, species) for species in (7, 8)]


def test_each_kind_gets_a_turn_before_one_repeats():
    kinds = [work.kind for work in play(Rotation(), HUNTS + BETTERS + TRAINING, 12)]
    assert all(set(kinds[start:start + 3]) == {SHINY, BETTER, TRAIN} for start in range(0, 12, 3))
    assert all(now != then for now, then in zip(kinds, kinds[1:]))


def test_species_take_turns_inside_a_kind():
    done = play(Rotation(), HUNTS + TRAINING, 10)
    assert {work.subject for work in done if work.kind == SHINY} == {1, 2, 3, 4, 5}


def test_a_kind_alone_changes_its_species_and_place():
    done = play(Rotation(), HUNTS, 20)
    assert all(now.subject != then.subject for now, then in zip(done, done[1:]))
    places = play(Rotation(), [Work(SHINY, 1, 'cave'), Work(SHINY, 1, 'forest'), Work(SHINY, 1, 'sea')], 6)
    assert len({work.place for work in places[:3]}) == 3


def test_a_missing_entry_goes_first_inside_its_kind_but_not_twice_in_a_row():
    missing = Work(CATCH, 9, 'cave', first=True)
    done = play(Rotation(), [Work(CATCH, 3), Work(CATCH, 4), missing, *TRAINING], 8)
    assert [work.subject for work in done if work.kind == CATCH] == [9, 3, 9, 4] or \
        [work.subject for work in done if work.kind == CATCH] == [9, 9, 9, 9]
    alone = play(Rotation(), [Work(CATCH, 3), missing], 4)
    assert [work.subject for work in alone] == [9, 3, 9, 3]


def test_a_legendary_takes_every_other_catch_turn_however_many_entries_are_missing():
    missing = [Work(CATCH, species, 'cave', first=True) for species in range(1, 9)]
    legend = Work(CATCH, 'legends', 'tower', first=True, legend=True)
    rotation = Rotation()
    # A save from before the rule, with none of them tried yet.
    done = play(rotation, [*missing, legend, *HUNTS, *BETTERS, *TRAINING], 32)
    catches = [work.subject for work in done if work.kind == CATCH]
    assert [subject == 'legends' for subject in catches] == [True, False] * (len(catches) // 2)
    assert len({subject for subject in catches if subject != 'legends'}) == len(catches) // 2
    assert Rotation(json.loads(json.dumps(rotation.to_dict()))).legend == rotation.legend


def test_no_shiny_is_hunted_for_the_last_place_while_a_missing_entry_can_have_it():
    missing = Work(CATCH, 9, 'cave', first=True)
    assert for_last_place([*HUNTS, missing, *TRAINING], True) == [missing, *TRAINING]
    for others, full in ((TRAINING, True), ([Work(CATCH, 3), *TRAINING], True), ([missing, *TRAINING], False)):
        assert for_last_place([*HUNTS, *others], full) == [*HUNTS, *others]


def test_the_likelier_better_copy_comes_more_often_and_a_rare_one_every_fifth_time():
    likely = [Work(BETTER, 1, odds=0.3), Work(BETTER, 2, odds=0.1), Work(BETTER, 3, odds=0.05)]
    works = [*likely, Work(BETTER, 8, odds=0.01, rare=True), Work(BETTER, 9, odds=0.002, rare=True), *TRAINING]
    rotation, subjects = Rotation(), []
    for _ in range(100):
        # The count of the turns since a rare one is in the save.
        rotation = Rotation(json.loads(json.dumps(rotation.to_dict())))
        subjects += [work.subject for work in play(rotation, works, 1) if work.kind == BETTER]
    assert len(subjects) == 50 and subjects[0] == 1
    assert [place for place, subject in enumerate(subjects) if subject in (8, 9)] == list(range(4, 50, 5))
    had = Counter(subjects)
    assert had[1] > had[2] > had[3] > 0 and had[8] > 0 and had[9] > 0
    assert all(now != then for now, then in zip(subjects, subjects[1:]))
    # With only rare ones left they take every turn.
    assert {work.subject for work in play(Rotation(), works[3:5], 4)} == {8, 9}


def test_the_places_of_one_better_copy_still_take_turns():
    works = [Work(BETTER, 1, 'cave', odds=0.3), Work(BETTER, 1, 'forest', odds=0.01)]
    assert {work.place for work in play(Rotation(), works, 2)} == {'cave', 'forest'}


def finishing(works, leads, frees=()):
    """``works`` with the species of ``leads``, {subject: level}, whose best copy trains beside one at level 100."""
    return [replace(work, rank=finish_rank(work.kind, leads.get(work.subject), work.subject in frees)) for work in works]


def test_a_species_whose_best_copy_trains_is_hunted_only_when_no_other_can_be():
    for hunts in (HUNTS, BETTERS):
        done = play(Rotation(), finishing(hunts + TRAINING, {1: 40, 2: 90}), 12)
        assert not {1, 2} & {work.subject for work in done if work.kind == hunts[0].kind}
    # With every species waiting the hunts go on, and they still change the species.
    done = play(Rotation(), finishing(HUNTS + TRAINING, dict.fromkeys(range(1, 6), 40)), 10)
    assert Counter(work.kind for work in done) == {SHINY: 5, TRAIN: 5}
    assert {work.subject for work in done if work.kind == SHINY} == {1, 2, 3, 4, 5}


def test_a_hunt_a_person_moved_up_does_not_wait_for_the_training():
    rotation = Rotation()
    rotation.steer({'op': LEAD, 'turns': [f'{BETTER}:1']})
    works = finishing(BETTERS + TRAINING, {1: 40})
    assert rotation.order(works)[0].name == f'{BETTER}:1'
    rotation.begin(rotation.order(works)[0])
    rotation.charge(TURN)
    assert f'{BETTER}:1' not in [work.name for work in play(rotation, works, 8)]


def test_a_short_pc_gives_two_training_turns_of_three_to_the_copy_nearest_to_100_that_frees_a_place():
    works = BETTERS + HUNTS + [Work(TRAIN, 7, first=True), Work(TRAIN, 1), Work(TRAIN, 2), Work(TRAIN, 3)]
    rotation, done = Rotation(), []
    # The nearest to 100, a shiny, frees no place.
    for _ in range(18):
        rotation = Rotation(json.loads(json.dumps(rotation.to_dict())))
        done += play(rotation, finishing(works, {1: 40, 2: 90, 3: 95}, frees=(1, 2)), 1)
    assert [work.subject for work in done if work.kind == TRAIN] == [2, 2, 7, 2, 2, 7]
    assert Counter(work.kind for work in done) == {TRAIN: 6, SHINY: 6, BETTER: 6}
    assert all(now.kind != then.kind for now, then in zip(done, done[1:]))
    plain = [work.subject for work in play(Rotation(), works, 12) if work.kind == TRAIN]
    assert plain == [work.subject for work in play(Rotation(), finishing(works, {1: 40, 2: 90}), 12) if work.kind == TRAIN]


def test_a_copy_that_frees_no_place_still_trains_while_the_pc_is_short():
    works = finishing([Work(TRAIN, 1), Work(TRAIN, 2), Work(TRAIN, 3)], {1: 40, 2: 90, 3: 95}, frees=(1, 2))
    assert [work.subject for work in play(Rotation(), works, 9)] == [2, 2, 1, 2, 2, 3, 2, 2, 1]


def test_the_cheaper_place_wins_between_places_that_waited_equally():
    assert Rotation().order([Work(SHINY, 1, 'far', cost=9), Work(SHINY, 1, 'near', cost=2)])[0].place == 'near'


OTHERS = [Work(EVOLVE, 1), Work(EVOLVE, 2), Work(BREED, 3), Work(BREED, 4), Work(EXPLORE, 5), Work(EXPLORE, 6)]


@pytest.mark.parametrize('played', range(1, 40))
def test_the_order_is_the_turns_that_follow(played):
    rotation, works = Rotation(), HUNTS + BETTERS + TRAINING + OTHERS
    play(rotation, works, played)
    # The one that runs and the three the Queue page shows after it.
    coming = rotation.order(works)[:4]
    assert [work.kind for work in coming] == [work.kind for work in play(rotation, works, 4)]


def test_the_order_changes_from_round_to_round_and_a_save_repeats_it():
    works = HUNTS + BETTERS + TRAINING + OTHERS
    rotation = Rotation()
    play(rotation, works, 9)
    copy = Rotation(json.loads(json.dumps(rotation.to_dict())))
    kinds = [work.kind for work in play(rotation, works, 60)]
    assert kinds == [work.kind for work in play(copy, works, 60)]
    assert all(now != then for now, then in zip(kinds, kinds[1:]))
    rounds = {tuple(kinds[start:start + 6]) for start in range(3, 57, 6)}
    assert all(len(set(kinds_in)) == 6 for kinds_in in rounds) and len(rounds) >= 8


def test_a_save_from_before_the_rounds_goes_on_with_the_kind_that_did_not_run_last():
    rotation = Rotation({'turns': 7, 'last': {SHINY: 7, BETTER: 6, TRAIN: 5}, 'kind': SHINY, 'spent': HUNT_TURN})
    kinds = [work.kind for work in play(rotation, HUNTS + BETTERS + TRAINING, 6)]
    assert kinds[0] != SHINY and all(now != then for now, then in zip(kinds, kinds[1:]))


@pytest.mark.parametrize('work, length', [(TRAINING[0], TURN), (HUNTS[0], HUNT_TURN), (BETTERS[0], HUNT_TURN)])
def test_a_turn_ends_after_its_time(work, length):
    rotation = Rotation()
    rotation.begin(work)
    rotation.charge(length - 1)
    assert not rotation.over
    rotation.charge(1)
    assert rotation.over


def test_a_turn_with_time_left_goes_on_with_another_species():
    rotation, works = Rotation(), HUNTS + TRAINING
    rotation.begin(HUNTS[0])
    rotation.charge(HUNT_TURN // 3)
    # It caught what it came for.
    [work, then] = rotation.order(works)[:2]
    assert (work.kind, then.kind) == (SHINY, TRAIN) and work.subject != HUNTS[0].subject
    rotation.begin(work)
    assert (rotation.turns, rotation.spent) == (1, HUNT_TURN // 3)
    rotation.charge(HUNT_TURN)
    assert rotation.order(works)[0].kind == TRAIN


def test_two_kinds_of_hunts_and_training_share_the_time_60_to_40():
    rotation, hours = Rotation(), Counter()
    for _ in range(30):
        work = rotation.order(HUNTS + BETTERS + TRAINING)[0]
        rotation.begin(work)
        while not rotation.over:
            rotation.charge(3600)
            hours[work.kind] += 1
    assert hours[SHINY] == hours[BETTER] and hours[TRAIN] / hours.total() == 0.4


def test_a_marathon_has_no_length():
    rotation = Rotation()
    rotation.begin(Work(MARATHON))
    rotation.charge(5 * TURN)
    assert not rotation.over


def skip(rotation, work, running=True):
    rotation.steer({'op': SKIP, 'turn': work.name, 'running': running})


def lead(rotation, *works):
    rotation.steer({'op': LEAD, 'turns': [work.name for work in works]})


def test_skipping_the_turn_under_way_ends_it_and_another_kind_follows():
    rotation, works = Rotation(), HUNTS + BETTERS + TRAINING
    for _ in range(9):
        work = rotation.order(works)[0]
        rotation.begin(work)
        rotation.charge(60)
        skip(rotation, work)
        assert rotation.over and rotation.order(works)[0].kind != work.kind
    rotation.begin(rotation.order(works)[0])
    assert not rotation.over


def test_a_turn_ends_also_when_its_pokemon_has_another_name_by_now():
    # It evolved during its training.
    rotation = Rotation({'turns': 4, 'last': {TRAIN: 4, 'train:133': 4}, 'kind': TRAIN, 'spent': 60})
    skip(rotation, Work(TRAIN, 134))
    assert rotation.over


def test_skipping_the_only_kind_changes_the_species():
    rotation = Rotation()
    rotation.begin(HUNTS[0])
    skip(rotation, HUNTS[0])
    assert rotation.order(HUNTS)[0].subject != HUNTS[0].subject


def test_a_marathon_can_be_skipped():
    rotation = Rotation()
    rotation.begin(Work(MARATHON))
    skip(rotation, Work(MARATHON))
    assert rotation.over


def test_skipping_a_later_turn_leaves_the_one_under_way():
    rotation, works = Rotation(), HUNTS + BETTERS + TRAINING
    rotation.begin(rotation.order(works)[0])
    skipped = rotation.order(works)[1]
    skip(rotation, skipped, running=False)
    assert not rotation.over
    rotation.charge(TURN)
    assert rotation.order(works)[0].kind not in (rotation.kind, skipped.kind)


def test_what_a_person_moved_up_comes_right_after_the_turn_under_way():
    rotation, works = Rotation(), HUNTS + BETTERS + TRAINING
    rotation.begin(HUNTS[0])
    last = rotation.order(works)[-1]
    lead(rotation, last, BETTERS[2])
    assert rotation.order(works)[0].kind == SHINY
    rotation.charge(TURN)
    assert rotation.kinds([SHINY, TRAIN, BETTER])[0] == last.kind
    done = play(rotation, works, 3)
    assert done[:2] == [last, BETTERS[2]] and rotation.wanted == []


def test_a_save_keeps_whose_turn_it_is():
    rotation = Rotation()
    play(rotation, HUNTS + TRAINING, 3)
    lead(rotation, TRAINING[1])
    skip(rotation, HUNTS[0])
    rotation.charge(70)
    again = Rotation(json.loads(json.dumps(rotation.to_dict())))
    assert again.to_dict() == rotation.to_dict() and again.order(HUNTS + TRAINING) == rotation.order(HUNTS + TRAINING)
    assert Rotation(None).order([]) == []
