"""Day Care breeding keeps gift and static families coming once their one copy is in hand."""
from types import SimpleNamespace

import pytest

from pokesim.gen2.policy import Goal
from pokesim.gen2.turns import Turns


@pytest.fixture(autouse=True)
def site(monkeypatch):
    """These fakes carry no navigation, so every training site is taken as reachable."""
    from pokesim.gen2 import collection, training
    monkeypatch.setattr(training, 'site', lambda policy, snapshot, project, mon: project.get('map') or training.SITE)
    monkeypatch.setattr(training, 'walk_points', lambda policy, snapshot, mid: collection.encounter_points(
        policy, snapshot, mid, 'grass'))


def mon(species, gender='Male', *, box=0, dvs=(10, 10, 10, 10, 10), level=30, **extra):
    fields = dict(species=species, name=str(species), gender=gender, egg=False, box=box, position=0, trainer_id=4321, dvs=dvs,
                  moves=(33, 0, 0, 0), level=level, friendship=70, held_item=0, experience=30000, stat_exp=(0,) * 5,
                  shiny=False)
    fields.update(extra)
    return SimpleNamespace(**fields)


def lead():
    return mon(157, box=None, dvs=(1,) * 5, moves=(57, 15, 53, 0), level=100, trainer_id=1)


def snapshot(stored, *, owned=None, boxes=(5,) * 14):
    return SimpleNamespace(party=(lead(),), stored=tuple(stored), daycare=(None, None), egg_ready=False,
                           owned=set(range(1, 252)) if owned is None else owned, money=50000, box_counts=boxes,
                           active_box=0, map=1, x=1, y=1, items=(), pockets={}, event=lambda flag: False)


def planner(data, demand):
    storage = Goal('storage', 'PC', 'GOLDENROD_POKECENTER_1F', 1, 1, 'up')
    return SimpleNamespace(data=data, collection={}, monitor_tables={}, clock=0, demand=demand, turns=Turns(),
                           completed={'red'}, storage_goal=lambda snapshot: storage, blocked={}, task_key=lambda menu: menu.key())


def test_gift_and_static_families_have_no_wild_source(real_data):
    from pokecore.gen2.breeding import single_source
    single = single_source(real_data)
    # Eevee and every Eeveelution, Tyrogue and the Hitmons, Togepi, Sudowoodo, Snorlax and Lapras.
    assert {133, 134, 135, 136, 196, 197, 236, 106, 107, 237, 175, 176, 185, 143, 131} <= set(single)
    assert single[196] == single[133] and 236 in single[237]
    # Ditto, Pikachu and the Odd Egg babies are wild, and legendaries cannot breed at all.
    assert not {132, 25, 172, 173, 174, 238, 239, 240, 147, 213, 249, 250, 243} & set(single)


def test_cable_demand_for_espeon_breeds_another_eevee(real_data):
    from pokesim.gen2.breeding import journey, pairings
    from pokesim.gen2.policy import Goal
    espeon, ditto = mon(196, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    policy = planner(real_data, {196: 1})
    goal = journey(policy, snapshot((espeon, ditto)), Goal)
    project = policy.collection['breeding']
    assert project['target'] == 133 and project['duplicate'] and sorted(project['species']) == [132, 196]
    assert goal.key == 'collection_breed_pc'
    # A boxed Eevee can become the requested Espeon.
    policy = planner(real_data, {196: 1})
    assert pairings(policy, snapshot((espeon, ditto, mon(133, dvs=(1, 2, 3, 4, 5))))) == []


@pytest.mark.parametrize(('egg_given', 'others', 'key'), [(False, 3, 'collection_breed_pc'), (False, 2, 'collection_breed_leave_0'),
                                                         (True, 3, 'collection_breed_leave_0')])
def test_the_man_takes_no_partner_from_a_full_party_before_his_odd_egg(real_data, egg_given, others, key):
    from pokesim.gen2.breeding import journey
    policy, pair = planner(real_data, {196: 1}), (mon(196, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7)))
    policy.person = lambda state, key, label, *place: Goal(key, label, place[0], 1, 1)
    journey(policy, snapshot(pair), Goal)
    for parent in pair:
        parent.box = None
    state = snapshot(())
    state.party = (lead(), *pair, *(mon(19 + index, box=None, dvs=(index, 2, 3, 4, 5)) for index in range(others)))
    state.event = lambda flag: egg_given and flag == 'EVENT_GOT_ODD_EGG'
    # Only Crystal has the Odd Egg.
    assert journey(policy, state, Goal).key == (key if real_data.game == 'crystal' else 'collection_breed_leave_0')
    if key == 'collection_breed_pc' and real_data.game == 'crystal':
        # With no place in the PC either the pair is given up, and no pair is bred for a while.
        from pokesim.gen2.breeding import BREED_KEY
        from pokesim.gen2.standdown import standing_down
        state.box_counts = (20,) * 14
        assert journey(policy, state, Goal) is None and not policy.collection['breeding'] and standing_down(policy, BREED_KEY)
        assert journey(policy, state, Goal) is None


def test_cable_demand_for_a_hitmon_breeds_tyrogue_and_waits_for_box_space(real_data):
    from pokesim.gen2.breeding import journey, pairings
    from pokesim.gen2.policy import Goal
    hitmonlee, ditto = mon(106, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    policy = planner(real_data, {237: 1})
    journey(policy, snapshot((hitmonlee, ditto)), Goal)
    assert policy.collection['breeding']['target'] == 236
    policy = planner(real_data, {237: 1})
    assert journey(policy, snapshot((hitmonlee, ditto), boxes=(20,) * 13 + (18,)), Goal) is None
    policy = planner(real_data, {})
    assert pairings(policy, snapshot((hitmonlee, ditto))) == []


def test_an_egg_of_a_species_held_needs_three_free_places(real_data):
    from pokesim.gen2.breeding import EGG_PLACES, pairings
    pair = mon(16, 'Female', dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    boxes = lambda free: (20,) * 13 + (20 - free,)  # noqa: E731
    policy = planner(real_data, {})
    assert pairings(policy, snapshot(pair, boxes=boxes(EGG_PLACES - 1)), spare=True) == []
    assert pairings(policy, snapshot(pair, boxes=boxes(EGG_PLACES)), spare=True)
    # Two that wait at the Day Care need their places back.
    away = snapshot(pair, boxes=boxes(EGG_PLACES + 1))
    away.daycare = mon(19), mon(21)
    assert pairings(policy, away, spare=True) == []
    # The egg of a missing entry may take the reserve, but never the last place. The party has five places here.
    missing = snapshot(pair, boxes=boxes(0), owned=set(range(1, 252)) - {16})
    assert pairings(policy, missing)
    missing.party = full_game().party[:5]
    assert pairings(policy, missing) == []


def full_game(**changes):
    """Six in the party, every box full and nothing that may go."""
    state = snapshot([mon(16, dvs=(1, 2, 3, 4, 5))], boxes=(20,) * 14)
    others = [mon(19 + index, box=None, level=100, dvs=(index, 2, 3, 4, 5)) for index in range(4)]
    state.party = (lead(), *others, mon(30, box=None, level=90, moves=(15, 0, 0, 0), dvs=(9,) * 5))
    vars(state).update(can_catch=False, **changes)
    return state


def test_the_free_places_leave_out_the_parents_and_the_egg_on_their_way(real_data):
    from pokesim.gen2.release import last_place, room
    policy = planner(real_data, {})
    state = snapshot([], boxes=(20,) * 13 + (16,))
    state.party, state.daycare = full_game().party, (mon(16), mon(132))
    assert room(policy, state) == 2
    policy.collection['breeding'] = {'target': 16}
    assert room(policy, state) == 1 and last_place(policy, state)
    # The egg is held now and fills a place of its own.
    policy.collection['breeding']['hatched'] = True
    assert room(policy, state) == 2 and not last_place(policy, state)


def lodging(data, locked=()):
    """A fresh policy, as after a restart, whose PC may let nothing go."""
    from pokesim import pcvalue
    policy = planner(data, {})
    policy.no_room = lambda state: not state.can_catch
    policy.person = lambda state, key, label, *place: Goal(key, label, place[0], 1, 1)
    policy.pc_rated = lambda state: [SimpleNamespace(status='floor', reason='Keep', entry=pcvalue.Entry(
        None, (mon.species, 0), mon.name, mon.level, dvs=mon.dvs, locked=mon.species in locked)) for mon in state.party]
    return policy


def left_there(policy, state):
    """The (Day Care place, party slot) of the lodger, or None."""
    from pokesim.gen2.breeding import arrive, lodge
    policy.goal = lodge(policy, state, Goal)
    if policy.goal is None:
        return None
    assert policy.goal.key.startswith('collection_breed_leave_') and arrive(policy, state) == 'a'
    return policy.menu.parent, policy.menu.slot


def test_a_full_game_leaves_a_level_100_at_the_day_care(real_data):
    # Slot 0 leads, slot 5 is below level 100.
    assert left_there(lodging(real_data), full_game()) == (1, 1)
    assert left_there(lodging(real_data, locked=(19, 20)), full_game()) == (1, 3)
    assert left_there(lodging(real_data, locked=(19, 20, 21, 22)), full_game()) is None
    # The only one that knows Surf stays to walk, and a shiny stays.
    state = full_game()
    state.party[0].moves, state.party[1].moves, state.party[2].dvs = (33, 0, 0, 0), (57, 0, 0, 0), (0, 2, 10, 10, 10)
    assert left_there(lodging(real_data), state) == (1, 3)
    # The one that would breed with the lodger there stays, and so does everyone while both places are taken.
    lodger = mon(19, 'Female', level=100, dvs=(7,) * 5)
    assert left_there(lodging(real_data), vary(daycare=(None, lodger), event=lambda flag: True)) == (0, 3)
    # Crystal's man first wants to give his Odd Egg, which has no place.
    assert left_there(lodging(real_data), vary(daycare=(None, lodger))) == (None if real_data.game == 'crystal' else (0, 3))
    assert left_there(lodging(real_data), vary(daycare=(mon(50), mon(51)))) is None
    # The last level 100 stays to fight.
    state = full_game()
    for member in (state.party[0], *state.party[2:]):
        member.level = 60
    assert left_there(lodging(real_data), state) is None
    # While something may go or a place is free, nobody leaves.
    assert left_there(lodging(real_data), vary(can_catch=True)) is None


def vary(**changes):
    state = full_game()
    vars(state).update(changes)
    return state


def test_the_lodger_comes_home_once_its_place_leaves_the_last_one_free(real_data):
    from pokesim.gen2.breeding import arrive, lodge
    inside = mon(19, level=100, experience=1000000, box=None)

    def home(boxed, party=5, money=5000):
        policy = lodging(real_data)
        state = vary(can_catch=True, daycare=(None, inside), box_counts=(20,) * 13 + (20 - boxed,), active_box=13, money=money)
        state.party = state.party[:party]
        policy.goal = lodge(policy, state, Goal)
        return policy, state
    # One free party slot is the last place.
    assert home(0)[0].goal is None
    policy, state = home(1)
    assert policy.goal.key == 'collection_breed_take_1' and arrive(policy, state) == 'a'
    assert (policy.menu.parent, policy.menu.slot) == (1, None)
    # Without the money the game goes on, and a full party first makes room at the PC.
    assert home(1, money=50)[0].goal is None
    policy, state = home(2, party=6)
    assert policy.goal.key == 'collection_breed_pc' and arrive(policy, state) == 'a' and policy.menu.operation == 'DEPOSIT'


def test_no_gift_and_no_contest_takes_the_last_place(real_data):
    from pokesim.gen2.quests import gifts
    policy = planner(real_data, {})
    policy.person = lambda snapshot, key, label, *place, **more: Goal(key, label, place[0], 1, 1)
    state = full_game(event=lambda flag: flag in ('EVENT_GOT_MASTER_BALL_FROM_ELM', 'EVENT_GOT_HM05_FLASH', 'EVENT_NEVER_MET_BILL'))
    for free, offered in ((2, True), (1, False), (0, False)):
        state.box_counts = (20,) * 13 + (20 - free,)
        state.can_catch = free > 0
        assert bool(gifts(policy, state, Goal)) == offered, free


def test_a_pair_no_plan_needs_is_bred_only_with_no_needed_pair_and_never_earns_money(real_data):
    from pokesim.gen2.breeding import journey, next_pair, pairings
    from pokesim.gen2.ledger import pairing_waits
    hitmonlee, espeon = mon(106, dvs=(10, 9, 8, 7, 6)), mon(196, dvs=(1, 2, 3, 4, 5))
    view = snapshot((hitmonlee, espeon, mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))))
    policy = planner(real_data, {})
    assert {row[0] for row in pairings(policy, view, spare=True)} == {133, 236}
    # The shop and the League count only the pairs a plan needs.
    assert not pairing_waits(policy, view)
    target = next_pair(policy, view)[0]
    journey(policy, view, Goal)
    assert policy.collection['breeding']['target'] == target and policy.collection['breeding']['duplicate']
    policy = planner(real_data, {237: 1})
    assert next_pair(policy, view)[0] == 236 and pairing_waits(policy, view)


def test_the_species_bred_last_waits_for_the_others(real_data):
    from pokecore.identity import family
    from pokesim.gen2.breeding import next_pair
    from pokesim.planning.jobs import BREED
    from pokesim.planning.rotation import TURN, Work
    view = snapshot((mon(106, dvs=(10, 9, 8, 7, 6)), mon(196, dvs=(1, 2, 3, 4, 5)),
                     mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))))
    policy, bred = planner(real_data, {}), []
    for _ in range(4):
        bred.append(next_pair(policy, view)[0])
        policy.turns.rotation.begin(Work(BREED, family(bred[-1])))
        policy.turns.rotation.charge(TURN)
    assert set(bred[:2]) == {133, 236} and bred[2:] == bred[:2]


def short_of_room(*more, free=5):
    """A game with few free places that could breed Eevee and Tyrogue and holds ``more``."""
    return snapshot((mon(106, dvs=(10, 9, 8, 7, 6)), mon(196, dvs=(1, 2, 3, 4, 5)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7)), *more),
                    boxes=(20,) * 13 + (20 - free,))


def test_short_of_room_only_one_egg_waits_and_it_hatches(real_data):
    from pokesim.gen2.breeding import hatching, pairings
    policy = planner(real_data, {})
    for free, breeds in ((5, False), (6, True)):
        assert pairings(policy, short_of_room(free=free), spare=True)
        assert bool(pairings(policy, short_of_room(*spare_eggs(1), free=free), spare=True)) is breeds
    # The PC would not keep what is in it, and it hatches all the same.
    state = short_of_room(mon(215, box=1, dvs=(15,) * 5), *spare_eggs(1))
    policy, state = hatcher(real_data, [lead()], state.stored, boxes=state.box_counts, owned=set(range(1, 252)))
    assert hatching(policy, state, Goal) is not None


def test_short_of_room_the_last_egg_is_never_laid_again(real_data):
    from pokecore.identity import family
    from pokesim.gen2.breeding import next_pair
    from pokesim.planning.jobs import BREED
    from pokesim.planning.rotation import Work
    for free, again in ((5, False), (6, True)):
        policy, view = planner(real_data, {}), short_of_room(free=free)
        view.stored = view.stored[1:]
        assert next_pair(policy, view)[0] == 133
        policy.turns.rotation.begin(Work(BREED, family(133)))
        assert bool(next_pair(policy, view)) is again


def test_short_of_room_an_egg_of_a_species_not_held_goes_first(real_data):
    from pokesim.gen2.breeding import next_pair
    for free, target in ((5, 133), (6, 236)):
        # A linked game asks for a Hitmontop, and a Tyrogue is held.
        policy = planner(real_data, {237: 1})
        assert next_pair(policy, short_of_room(mon(236, dvs=(1, 1, 1, 1, 1)), free=free))[0] == target


def test_a_pair_bred_short_of_room_brings_both_parents_home(real_data):
    """Three free places hold the egg and leave two, whatever the party has to put away for the way there and back."""
    from pokesim.gen2.breeding import EGG_PLACES, pairings
    from pokesim.gen2.release import last_place, room
    state, policy = short_of_room(free=EGG_PLACES), planner(real_data, {})
    state.party = full_game().party
    assert pairings(policy, state, spare=True) and room(policy, state) == EGG_PLACES
    first, _, second = state.stored
    state.stored, state.daycare, state.box_counts = (state.stored[1],), (first, second), (20,) * 13 + (20 - EGG_PLACES - 2,)
    policy.collection['breeding'] = {'target': 236, 'parents': [], 'species': [106, 132], 'duplicate': True}
    # A catch may not take the places of the parents and the egg.
    assert room(policy, state) == EGG_PLACES - 1 and not last_place(policy, state)


def test_the_last_parent_of_a_single_source_family_stays_home(real_data):
    from pokecore.gen2.breeding import breeding_stock
    assert breeding_stock(real_data, [132, 196, 25, 143]) == {132, 196, 143}
    assert breeding_stock(real_data, [132, 132, 133, 196, 25, 143, 143]) == set()


def test_collection_keeps_a_ditto_after_the_pokedex_is_complete(real_data):
    from pokesim.gen2.collection import prerequisites
    policy, state = SimpleNamespace(data=real_data), snapshot((mon(133),))
    assert 132 in prerequisites(policy, state)
    assert prerequisites(policy, state) is prerequisites(policy, state)
    from dataclasses import replace
    from pokecore.gen2.ram import Mon
    ditto = Mon(132, 'DITTO', 30, 90, 90, 0, 0, (144, 0, 0, 0), (10, 0, 0, 0), (10, 0, 0, 0),
                (90, 50, 50, 50, 50, 50), 30000, (10,) * 5, (0,) * 5, 4321, 70)
    state.daycare = (ditto, None)
    held = prerequisites(policy, state)
    assert 132 not in held
    # The cartridge adds experience to each Day Care parent on every step.
    state.daycare = (replace(ditto, experience=30001), None)
    assert prerequisites(policy, state) is held
    assert 132 not in prerequisites(policy, snapshot((mon(132, 'Genderless'),)))


def test_happiness_levels_follow_the_cartridge_tiers():
    from pokesim.gen2.training import happiness_levels
    assert happiness_levels(220) == 0
    assert happiness_levels(219) == 1
    assert happiness_levels(120) == 37
    assert happiness_levels(70) == 49


def test_cable_demand_evolves_a_spare_eevee_and_tyrogue(real_data):
    from pokesim.gen2.training import projects
    policy = SimpleNamespace(data=real_data)
    eevee = mon(133, level=20, experience=8000, friendship=220)
    state = snapshot((eevee,))
    assert not projects(policy, state, 'night')
    assert {row[4] for row in projects(policy, state, 'night', {197: 1})} == {197}
    assert not projects(policy, state, 'day', {197: 1})
    # Attack above Defense at level 20 makes Hitmonlee.
    tyrogue = mon(236, level=19, experience=6000, dvs=(10, 15, 0, 10, 10))
    state = snapshot((tyrogue,))
    assert {row[4] for row in projects(policy, state, 'day', {106: 1, 107: 1})} == {106}


def test_kept_projects_answer_again_only_when_an_input_changes(real_data, monkeypatch):
    from types import SimpleNamespace
    from pokesim.gen2 import training
    asked = []
    real = training.projects
    monkeypatch.setattr(training, 'projects', lambda *args: asked.append(args) or real(*args))
    policy = SimpleNamespace(data=real_data, demand={197: 1}, collection={})
    state = snapshot((mon(133, level=20, experience=8000, friendship=220),))
    first = training.kept_projects(policy, state, 'night')
    assert {row[4] for row in first} == {197}
    first.clear()
    assert training.kept_projects(policy, state, 'night') and len(asked) == 1
    assert not training.kept_projects(policy, state, 'day') and len(asked) == 2
    policy.demand = {}
    assert not training.kept_projects(policy, state, 'night') and len(asked) == 3


def test_eevee_waits_without_exp_share_for_the_time_of_day(real_data):
    from pokesim.gen2 import kinds
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity, journey
    share = real_data.items['EXP_SHARE']
    eevee = mon(133, box=None, level=40, friendship=218, held_item=share)
    state = snapshot(())
    state.party = (lead(), eevee)
    state.owned -= {197}
    state.map = real_data.map_ids['GOLDENROD_CITY']
    policy = planner(real_data, {})
    policy.collection['training'] = kinds.project({'identity': identity(eevee), 'target': 197, 'item': None,
                                                   'species': 133, 'terminal': False})
    day = SimpleNamespace(byte=lambda name: 1)
    goal = journey(policy, state, day, Goal)
    assert goal.key == 'collection_take' and policy.collection['take_slot'] == 1
    eevee.held_item = 0
    state.items = ((share, 1),)
    assert journey(policy, state, day, Goal) is None
    assert policy.collection['training'] is None
    # Time of day 2 is night, when Eevee becomes Umbreon.
    journey(policy, state, SimpleNamespace(byte=lambda name: 2), Goal)
    assert policy.collection['training']['target'] == 197


def egg(species, cycles=20, **extra):
    """The game keeps an egg's remaining egg cycles in the friendship byte."""
    return mon(species, egg=True, level=5, friendship=cycles, **extra)


def hatcher(data, party, stored, *, boxes=(5,) * 14, daycare=(None, None), release=None, owned=None):
    # The eggs belong to unregistered species unless a test says otherwise.
    eggs = {mon.species for mon in tuple(party) + tuple(stored) if mon.egg}
    state = snapshot(stored, boxes=boxes, owned=set(range(1, 252)) - eggs if owned is None else owned)
    state.party, state.daycare = tuple(party), daycare
    policy = planner(data, {})
    policy.decisions = 1000
    policy.release_target = lambda snapshot: release
    policy.person = lambda snapshot, key, label, map_name, script: SimpleNamespace(key=key, map_name=map_name)
    return policy, state


def test_a_boxed_egg_stops_its_line_from_breeding_again(real_data):
    from pokesim.gen2.breeding import journey, pairings
    from pokesim.gen2.policy import Goal
    eevee, ditto = mon(196, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    policy = planner(real_data, {196: 1})
    assert any(row[0] == 133 for row in pairings(policy, snapshot((eevee, ditto))))
    policy = planner(real_data, {196: 1})
    boxed = snapshot((eevee, ditto, egg(133, box=1, dvs=(2, 2, 2, 2, 2))))
    assert not any(row[0] == 133 for row in pairings(policy, boxed))
    assert journey(policy, boxed, Goal) is None and policy.collection.get('breeding') is None
    policy = planner(real_data, {196: 1})
    policy.collection['breeding'] = {'target': 133, 'parents': [[4321, [10, 9, 8, 7, 6]], [4321, [3, 4, 5, 6, 7]]],
                                     'species': [196, 132], 'duplicate': True}
    boxed.egg_ready = True
    policy.person = lambda *args: pytest.fail('collected another egg while one was boxed')
    assert journey(policy, boxed, Goal) is None and policy.collection['breeding'] is None


def test_hatching_withdraws_boxed_eggs_into_a_free_party_slot(real_data):
    from pokesim.gen2.breeding import HATCH_BATCH, arrive, hatching, journey
    from pokesim.gen2.menus import ChangeBox, Storage
    from pokesim.gen2.policy import Goal
    eggs = [egg(215, box=2, position=i, dvs=(i,) * 5) for i in range(7)]
    policy, state = hatcher(real_data, [lead()], eggs)
    from pokesim.gen2.training import journey as train
    assert train(policy, state, None, Goal).key == 'collection_hatch_pc'
    goal = hatching(policy, state, Goal)
    assert goal.key == 'collection_hatch_pc'
    policy.goal = goal
    assert arrive(policy, state) == 'a' and policy.menu == ChangeBox(2)
    state.active_box = 2
    assert arrive(policy, state) == 'a' and policy.menu == Storage('WITHDRAW', 0, 1)
    # A decision while the PC menu still moves the egg.
    assert journey(policy, state, Goal) is None
    state.party, state.stored = (lead(), eggs[0]), tuple(eggs[1:])
    assert journey(policy, state, Goal) is None
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'
    state.party = (lead(),) + tuple(eggs[:HATCH_BATCH])
    state.stored = tuple(eggs[HATCH_BATCH:])
    assert hatching(policy, state, Goal) is None
    state.party = (lead(), eggs[0], mon(215, box=None, level=5))
    assert hatching(policy, state, Goal) is None


def test_hatching_swaps_a_spare_for_an_egg_and_never_stores_an_egg(real_data):
    from pokesim.gen2.breeding import arrive, hatching
    from pokesim.gen2.menus import Storage
    from pokesim.gen2.policy import Goal
    surf = mon(72, box=None, moves=(57, 0, 0, 0), level=40)
    trainee = mon(169, box=None, dvs=(2, 10, 8, 13, 8), level=66)
    spare = mon(143, box=None, level=50)
    party = [lead(), egg(215, box=None), surf, trainee, spare, mon(218, box=None, level=5)]
    policy, state = hatcher(real_data, party, [egg(215, box=0, dvs=(3,) * 5)])
    policy.collection['training'] = {'identity': [4321, [2, 10, 8, 13, 8]]}
    # A finished activity can leave its whole team on record.
    policy.collection['activity_team'] = ['2d3b3da9cc2c33ad8262fa21', '89b357461d992da1f414fbc0']
    policy.collection['hatch_fill'] = True
    policy.goal = hatching(policy, state, Goal)
    assert policy.goal.key == 'collection_hatch_pc'
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)
    state.party = (lead(), egg(215, box=None), surf, trainee)
    state.party += (egg(215, box=None, dvs=(4,) * 5), egg(215, box=None, dvs=(5,) * 5))
    policy.collection['hatch_fill'] = True
    # Three eggs are out and one still waits, so the lead's second Surf user makes room and no egg does.
    policy.goal = hatching(policy, state, Goal)
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 2, 6)
    policy.menu = None
    policy.collection['hatch_fill'], policy.collection['hatch_ops'] = True, 0
    state.party = (lead(), egg(215, box=None), surf, trainee, egg(215, box=None, dvs=(4,) * 5), spare)
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)


def test_hatching_waits_for_a_free_box_slot(real_data):
    from pokesim.gen2.breeding import hatching
    from pokesim.gen2.policy import Goal
    party = [lead(), mon(72, box=None, moves=(57, 0, 0, 0)), mon(218, box=None, level=5), mon(143, box=None, level=50)]
    party += [mon(16, box=None, dvs=(1, 2, 3, 4, 5)), mon(17, box=None, dvs=(5, 4, 3, 2, 1))]
    policy, state = hatcher(real_data, party, [egg(215)], boxes=(20,) * 14)
    assert hatching(policy, state, Goal) is None
    policy, state = hatcher(real_data, party, [egg(215)])
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'


SHORT = (20,) * 13 + (18,)    # Two free slots, below the reserve of five.


def spare_eggs(count, start=0):
    """Eggs the PC would not keep, beside a boxed copy of the species with better DVs."""
    return [egg(215, box=0, position=i, dvs=(i % 8,) * 5) for i in range(start, start + count)]


def fetch_all(policy, state, goal):
    """Play the PC visit of a hatching trip until no more is asked for. Returns its PC steps."""
    from pokesim.gen2.breeding import arrive, hatching
    from pokesim.gen2.menus import ChangeBox
    steps = 0
    while (asked := hatching(policy, state, goal)) is not None:
        policy.goal, steps = asked, steps + 1
        assert steps < 40 and asked.key == 'collection_hatch_pc' and arrive(policy, state) == 'a'
        task, counts = policy.menu, list(state.box_counts)
        if isinstance(task, ChangeBox):
            state.active_box = task.box
            continue
        if task.operation == 'DEPOSIT':
            gone = state.party[task.slot]
            state.party = tuple(row for row in state.party if row is not gone)
            gone.box, gone.position = state.active_box, 19
            state.stored += (gone,)
            counts[state.active_box] += 1
        else:
            out = next(row for row in state.stored if (row.box, row.position) == (state.active_box, task.slot))
            state.stored = tuple(row for row in state.stored if row is not out)
            out.box = None
            state.party += (out,)
            counts[state.active_box] -= 1
        state.box_counts = tuple(counts)
    return steps


def test_a_short_pc_hatches_every_waiting_egg_and_fills_the_party_in_one_visit(real_data):
    from pokesim.gen2.breeding import hatching
    owned = set(range(1, 252))
    boxed = [mon(215, box=1, dvs=(15,) * 5), *spare_eggs(7)]
    for boxes, fetched in (((5,) * 14, False), (SHORT, True)):
        policy, state = hatcher(real_data, [lead()], boxed[:3], owned=owned, boxes=boxes)
        assert (hatching(policy, state, Goal) is not None) is fetched
    policy, state = hatcher(real_data, [lead()], boxed, owned=owned, boxes=SHORT)
    fetch_all(policy, state, Goal)
    assert [row.egg for row in state.party] == [False] + [True] * 5
    # The eggs left their box slots, but they still need one each once they hatch.
    assert sum(20 - count for count in state.box_counts) == 7
    # No second visit until all of them have hatched, however much is short.
    state.party[1].egg = False
    for _ in range(3):
        assert hatching(policy, state, Goal) is None
    for row in state.party[1:]:
        row.egg = False
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'
    fetch_all(policy, state, Goal)
    assert sum(row.egg for row in state.party) == 2 and not any(row.egg for row in state.stored)


def test_a_short_pc_leaves_the_running_job_its_party(real_data):
    from pokesim.gen2.breeding import hatching
    surf, fly = mon(72, box=None, moves=(57, 0, 0, 0), level=40), mon(18, box=None, moves=(19, 0, 0, 0), level=51)
    trainee, ace = mon(169, box=None, dvs=(2, 10, 8, 13, 8), level=66), mon(143, box=None, level=90)
    party = [mon(157, box=None, level=30), surf, fly, trainee, ace, mon(218, box=None, level=5)]
    policy, state = hatcher(real_data, party, [mon(215, box=1, dvs=(15,) * 5), *spare_eggs(7)], boxes=SHORT,
                            owned=set(range(1, 252)))
    policy.collection['training'] = {'identity': [4321, [2, 10, 8, 13, 8]], 'species': 169}
    fetch_all(policy, state, Goal)
    # The strongest fighter stays too.
    assert all(any(row is stays for row in state.party) for stays in party[:5]) and sum(row.egg for row in state.party) == 1
    # The full party ends the trip, so one hatched egg starts no visit for one more.
    assert 'hatch_fill' not in policy.collection
    assert hatching(policy, state, Goal) is None


def test_with_every_box_and_the_party_full_no_egg_is_fetched(real_data):
    from pokesim.gen2.breeding import hatching
    party = [lead(), *(mon(143, box=None, level=50 + i, dvs=(i,) * 5) for i in range(5))]
    policy, state = hatcher(real_data, party, [mon(215, box=1, dvs=(15,) * 5), *spare_eggs(7)], boxes=(20,) * 14,
                            owned=set(range(1, 252)))
    assert all(hatching(policy, state, Goal) is None for _ in range(5))
    # With a free party slot the eggs come out and leave room in the box.
    policy, state = hatcher(real_data, party[:5], [mon(215, box=1, dvs=(15,) * 5), *spare_eggs(7)], boxes=(20,) * 14,
                            owned=set(range(1, 252)))
    fetch_all(policy, state, Goal)
    assert len(state.party) == 6 and sum(row.egg for row in state.party) >= 3


def test_eggs_hatch_at_the_last_place_without_taking_it(real_data):
    """A carried egg holds a party place and gives its box place back, so it counts once and so does what hatches."""
    from pokesim.gen2.breeding import pairings
    from pokesim.gen2.release import last_place, room
    eevee, ditto = mon(196, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    party = [lead(), *(mon(143, box=None, level=50 + i, dvs=(i,) * 5) for i in range(5))]
    policy, state = hatcher(real_data, party, [eevee, ditto, *spare_eggs(2)], boxes=(20,) * 13 + (19,))
    policy.demand = {196: 1}
    assert last_place(policy, state) and not pairings(policy, state)
    fetch_all(policy, state, Goal)
    carried = [row for row in state.party if row.egg]
    assert len(carried) == 2 and room(policy, state) == 1
    for row in carried:
        row.egg = False
    assert room(policy, state) == 1 and not pairings(policy, state)


def test_no_pair_is_bred_while_three_eggs_wait(real_data):
    from pokesim.gen2.breeding import journey, pairings
    eevee, ditto = mon(196, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    for waiting, breeds in ((2, True), (3, False)):
        policy = planner(real_data, {196: 1})
        state = snapshot((eevee, ditto, *spare_eggs(waiting - 1)))
        state.party += (egg(215, box=None, dvs=(9,) * 5),)
        policy.collection['hatching'] = [[4321, [9] * 5, 215]]
        assert bool(pairings(policy, state)) is breeds
        journey(policy, state, Goal)
        assert bool(policy.collection.get('breeding')) is breeds


def test_eggs_that_stop_the_breeding_hatch_with_room_in_the_pc_too(real_data):
    """An egg the PC would not keep never leaves by itself, so three of them would stop new pairs for good."""
    from pokesim.gen2.breeding import hatching, journey, pairings
    eevee, ditto = mon(196, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', dvs=(3, 4, 5, 6, 7))
    held = (eevee, ditto, mon(215, box=1, dvs=(15,) * 5))
    owned = set(range(1, 252))
    policy, state = hatcher(real_data, [lead()], [*held, *spare_eggs(2)], owned=owned)
    policy.demand = {196: 1}
    # Two stop nothing, so they wait as before.
    assert hatching(policy, state, Goal) is None and pairings(policy, state)
    policy, state = hatcher(real_data, [lead()], [*held, *spare_eggs(3)], owned=owned)
    policy.demand = {196: 1}
    assert not pairings(policy, state)
    fetch_all(policy, state, Goal)
    assert sum(row.egg for row in state.party) == 3
    journey(policy, state, Goal)
    assert not policy.collection.get('breeding')
    for row in state.party:
        row.egg = False
    journey(policy, state, Goal)
    assert policy.collection['breeding']['target'] == 133


def test_an_egg_a_trip_brought_out_stays_carried_until_it_hatches(real_data):
    """One of three hatches, so the two left no longer stop the breeding and the PC has room."""
    from pokesim.gen2.breeding import carried, hatching
    policy, state = hatcher(real_data, [lead()], [mon(215, box=1, dvs=(15,) * 5), *spare_eggs(3)],
                            owned=set(range(1, 252)))
    fetch_all(policy, state, Goal)
    eggs = [row for row in state.party if row.egg]
    assert len(eggs) == 3 and all(carried(policy, state, row) for row in eggs)
    eggs[0].egg = False
    assert all(carried(policy, state, row) for row in eggs[1:])
    # One that a full party sent back comes out again.
    boxed = eggs[2]
    boxed.box = 0
    state.party = tuple(row for row in state.party if row is not boxed and row is not eggs[1])
    state.stored = (*state.stored, boxed)
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'


def test_training_sends_an_egg_to_the_pc_last(real_data):
    from pokesim.gen2.menus import Storage
    from pokesim.gen2.training import arrive
    trainee = mon(169, box=3, position=4, dvs=(2, 10, 8, 13, 8), level=66)
    party = (lead(), mon(72, box=None, moves=(57, 0, 0, 0), level=40), egg(215, box=None),
             mon(18, box=None, moves=(19, 0, 0, 0), level=51), mon(143, box=None, level=50), mon(218, box=None, level=12))
    state = snapshot((trainee,))
    state.party = party
    policy = planner(real_data, {})
    policy.collection['training'] = {'identity': [4321, [2, 10, 8, 13, 8]]}
    policy.goal = SimpleNamespace(key='collection_train_pc')
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)


def test_an_egg_brought_out_to_hatch_goes_back_to_the_pc_only_far_from_hatching(real_data):
    from pokesim.gen2.breeding import egg_key, hatching
    from pokesim.gen2.menus import Storage
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import arrive
    trainee = mon(124, box=3, position=4, dvs=(2, 10, 8, 13, 8), level=48)
    carried = egg(215, cycles=1, box=None, dvs=(13, 5, 7, 10, 3))
    # Besides the lead and the egg, every member is the only holder of a field move.
    party = (lead(), carried, mon(72, box=None, moves=(148, 0, 0, 0), level=40), mon(18, box=None, moves=(19, 0, 0, 0), level=51),
             mon(40, box=None, moves=(70, 0, 0, 0), level=45), mon(54, box=None, moves=(127, 0, 0, 0), level=30))
    policy, state = hatcher(real_data, party, [trainee, egg(215, box=0, dvs=(3,) * 5)])
    policy.collection['training'] = {'identity': [4321, [2, 10, 8, 13, 8]]}
    policy.collection['hatching'] = [egg_key(carried)]
    policy.goal = SimpleNamespace(key='collection_train_pc')
    # The egg is one cycle from hatching.
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)
    carried.friendship = 2
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 1, 6)
    # The freed slot is the waiting trainee's.
    state.party = (party[0], *party[2:])
    state.stored = (*state.stored, carried)
    carried.box = 0
    policy.collection['hatch_fill'] = True
    assert hatching(policy, state, Goal) is None


def test_fetching_the_exp_share_keeps_the_trainee_beside_a_carried_egg(real_data):
    from pokesim.gen2.breeding import egg_key
    from pokesim.gen2.menus import Storage
    from pokesim.gen2.training import arrive
    holder = mon(12, box=3, position=4, dvs=(7, 7, 7, 7, 7), level=30)
    trainee = mon(93, box=None, dvs=(2, 10, 8, 13, 8), level=26)
    carried = egg(32, cycles=1, box=None, dvs=(9, 1, 6, 4, 9))
    party = (lead(), carried, trainee, mon(18, box=None, moves=(19, 0, 0, 0), level=51),
             mon(40, box=None, moves=(70, 0, 0, 0), level=45), mon(54, box=None, moves=(127, 0, 0, 0), level=30))
    policy, state = hatcher(real_data, party, [holder])
    policy.collection['training'] = {'identity': [4321, [2, 10, 8, 13, 8]]}
    policy.collection['share_holder'] = [4321, [7, 7, 7, 7, 7]]
    policy.collection['hatching'] = [egg_key(carried)]
    policy.goal = SimpleNamespace(key='collection_train_pc')
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)
    carried.friendship = 2
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 1, 6)


def test_a_carried_egg_hatches_before_the_next_trainee_swaps_in(real_data, monkeypatch):
    from pokesim.gen2 import kinds
    from pokesim.gen2.breeding import egg_key, hatching
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import journey
    party = [lead(), mon(72, box=None, moves=(250, 0, 0, 0)), mon(18, box=None, moves=(19, 0, 0, 0)),
             mon(40, box=None, moves=(70, 0, 0, 0)), mon(54, box=None, moves=(127, 0, 0, 0)), mon(143, box=None, level=50)]
    policy, state = hatcher(real_data, party, [egg(215)])
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'
    carried = egg(215, cycles=1, box=None)
    trainee = mon(93, box=3, position=4, dvs=(2, 10, 8, 13, 8), level=26)
    policy, state = hatcher(real_data, [*party[:5], carried], [trainee, egg(215, box=0, dvs=(3,) * 5)])
    policy.collection['training'] = kinds.project({'identity': [4321, [2, 10, 8, 13, 8]], 'target': 93, 'item': None,
                                                   'species': 93, 'terminal': True, 'level_goal': 54})
    policy.collection['hatching'] = [egg_key(carried)]
    state.items = ((real_data.items['EXP_SHARE'], 1),)
    clock = SimpleNamespace(byte=lambda name: 1)
    monkeypatch.setattr('pokesim.gen2.collection.encounter_points', lambda *args: [(9, 31, 0)])
    goal = journey(policy, state, clock, Goal)
    assert goal.key == 'collection_train' and goal.label.startswith('Walk to hatch the egg')
    # Two cycles of walking cost the trainee more than a PC trip.
    carried.friendship = 2
    assert journey(policy, state, clock, Goal).key == 'collection_train_pc'
    carried.friendship = 1
    # The hatched partner is a spare.
    state.party = (*party[:5], mon(215, box=None, level=5))
    assert journey(policy, state, clock, Goal).key == 'collection_train_pc'


def test_a_boxed_exp_share_holder_comes_out_once_a_carried_egg_hatches(real_data, monkeypatch):
    from pokesim.gen2 import kinds
    from pokesim.gen2.breeding import egg_key
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity, journey
    holder = mon(12, box=3, position=4, dvs=(7,) * 5, held_item=real_data.items['EXP_SHARE'])
    trainee = mon(93, box=None, dvs=(2, 10, 8, 13, 8), level=26)
    carried = egg(215, cycles=1, box=None)
    # Besides the lead, the trainee and the egg, every member is the only holder of a field move.
    party = [lead(), trainee, mon(72, box=None, moves=(250, 0, 0, 0)), mon(18, box=None, moves=(19, 0, 0, 0)),
             mon(40, box=None, moves=(70, 0, 0, 0)), carried]
    policy, state = hatcher(real_data, party, [holder, egg(215, box=0, dvs=(3,) * 5)])
    policy.collection['training'] = kinds.project({'identity': identity(trainee), 'target': 93, 'item': None,
                                                   'species': 93, 'terminal': True, 'level_goal': 54})
    policy.collection['hatching'] = [egg_key(carried)]
    clock = SimpleNamespace(byte=lambda name: 1)
    monkeypatch.setattr('pokesim.gen2.collection.encounter_points', lambda *args: [(9, 31, 0)])
    goal = journey(policy, state, clock, Goal)
    assert goal.key == 'collection_train' and goal.label.startswith('Walk to hatch the egg')
    # The hatched partner is a spare, and the holder takes its slot ahead of the boxed egg.
    state.party = (*party[:5], mon(215, box=None, level=5))
    assert journey(policy, state, clock, Goal).key == 'collection_hatch_pc'
    assert policy.collection['share_holder'] == identity(holder)


def test_a_holder_named_for_a_project_that_ended_does_not_hold_back_the_eggs(real_data):
    from pokesim.gen2.breeding import hatching
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import identity
    holder = mon(12, box=3, position=4, dvs=(7,) * 5, held_item=real_data.items['EXP_SHARE'])
    policy, state = hatcher(real_data, [lead()], [holder, egg(215, box=0, dvs=(3,) * 5)])
    policy.collection['share_holder'] = identity(holder)
    policy.collection['training'] = None
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'


def test_eggs_of_a_registered_species_never_hold_up_training(real_data, monkeypatch):
    from pokesim.gen2 import kinds
    from pokesim.gen2.breeding import arrive, egg_key, hatching
    from pokesim.gen2.menus import ChangeBox, Storage
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.training import journey
    party = [lead(), mon(72, box=None, moves=(250, 0, 0, 0)), mon(18, box=None, moves=(19, 0, 0, 0)),
             mon(40, box=None, moves=(70, 0, 0, 0)), mon(54, box=None, moves=(127, 0, 0, 0)), mon(143, box=None, level=50)]
    # Three would stop the breeding, and then all of them hatch.
    sneasel = [egg(215, box=0, position=i, dvs=(i,) * 5) for i in range(2)]
    owned = set(range(1, 252))
    policy, state = hatcher(real_data, party[:5], [mon(215, box=1), *sneasel], owned=owned)
    assert hatching(policy, state, Goal) is None
    # First no Sneasel is held, then the egg has rarer DVs than the held one.
    for stored in (sneasel, [mon(215, box=1), egg(215, box=0, dvs=(9,) * 5)]):
        policy, other = hatcher(real_data, party[:5], stored, owned=owned)
        assert hatching(policy, other, Goal).key == 'collection_hatch_pc'
    policy, state = hatcher(real_data, party[:5], [mon(215, box=1), *sneasel], owned=owned)
    policy.demand = {215: 1}
    assert hatching(policy, state, Goal).key == 'collection_hatch_pc'
    # An egg of an unregistered species comes ahead of the duplicates.
    policy, state = hatcher(real_data, party[:5], [mon(215, box=1), *sneasel, egg(204, box=3, position=0)],
                            owned=owned - {204, 205})
    policy.goal = hatching(policy, state, Goal)
    assert policy.goal.key == 'collection_hatch_pc'
    assert arrive(policy, state) == 'a' and policy.menu == ChangeBox(3)
    state.active_box = 3
    assert arrive(policy, state) == 'a' and policy.menu == Storage('WITHDRAW', 0, 5)
    # A duplicate egg already in a full party never blocks the trainee swap.
    carried = egg(215, box=None, dvs=(2,) * 5)
    trainee = mon(169, box=3, position=4, dvs=(2, 10, 8, 13, 8), level=40)
    policy, state = hatcher(real_data, [*party[:5], carried], [trainee, mon(215, box=1), *sneasel], owned=owned)
    policy.collection['training'] = kinds.project({'identity': [4321, [2, 10, 8, 13, 8]], 'target': 169,
                                                   'item': None, 'species': 169, 'terminal': True, 'level_goal': 54})
    policy.collection['hatching'] = [egg_key(carried)]
    state.items = ((real_data.items['EXP_SHARE'], 1),)
    clock = SimpleNamespace(byte=lambda name: 1)
    monkeypatch.setattr('pokesim.gen2.collection.encounter_points', lambda *args: [(9, 31, 0)])
    assert journey(policy, state, clock, Goal).key == 'collection_train_pc'


def test_a_full_party_hatches_its_eggs_before_fetching_a_boxed_parent(real_data):
    from pokesim.gen2.breeding import egg_key, journey
    from pokesim.gen2.policy import Goal
    ditto, porygon2 = mon(132, 'Genderless', box=0, position=19, dvs=(1, 2, 6, 4, 1)), mon(233, 'Genderless', box=3, dvs=(2, 2, 0, 1, 14))
    carried = [egg(133, box=None, dvs=(9, 15, 6, 2, 1)), egg(204, box=None, dvs=(0, 4, 2, 6, 0))]
    holders = [mon(72, box=None, moves=(148, 0, 0, 0)), mon(18, box=None, moves=(19, 0, 0, 0)), mon(40, box=None, moves=(70, 0, 0, 0))]
    policy, state = hatcher(real_data, [lead(), *holders, *carried], [ditto, porygon2])
    policy.collection['hatching'] = [egg_key(mon) for mon in carried]
    policy.collection['breeding'] = {'target': 137, 'parents': [[4321, [1, 2, 6, 4, 1]], [4321, [2, 2, 0, 1, 14]]],
                                     'species': [132, 233], 'duplicate': True}
    assert journey(policy, state, Goal).key == 'collection_hatch'
    # The hatched partner is a spare the PC can take.
    state.party = (lead(), *holders, mon(133, box=None, level=5), carried[1])
    assert journey(policy, state, Goal).key == 'collection_breed_pc'


def test_the_day_care_man_returns_his_partner_after_the_waiting_egg(real_data):
    """With an egg waiting the Day Care man stands outside on Route 34."""
    from pokesim.gen2.breeding import journey
    from pokesim.gen2.policy import Goal
    ditto, porygon2 = mon(132, 'Genderless', box=None, dvs=(1, 2, 6, 4, 1)), mon(233, 'Genderless', box=None, dvs=(2, 2, 0, 1, 14))
    policy, state = hatcher(real_data, [lead(), egg(137, box=None)], [], daycare=(ditto, porygon2))
    policy.collection['breeding'] = {'target': 137, 'parents': [[4321, [1, 2, 6, 4, 1]], [4321, [2, 2, 0, 1, 14]]],
                                     'species': [132, 233], 'duplicate': True}
    state.egg_ready = True
    assert journey(policy, state, Goal).key == 'collection_breed_egg'
    state.egg_ready = False
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'


def eevee_project(data, *, party=(), stored=(), care=(True, True), **extra):
    """A running project for a spare Eevee, with its Espeon and Ditto in care or, where ``care`` is False, boxed."""
    pair = mon(196, box=None, dvs=(10, 9, 8, 7, 6)), mon(132, 'Genderless', box=None, dvs=(3, 4, 5, 6, 7))
    boxed = [mon(one.species, one.gender, box=4, position=i, dvs=one.dvs) for i, one in enumerate(pair) if not care[i]]
    policy, state = hatcher(data, [lead(), *party], [*stored, *boxed], owned=set(range(1, 252)),
                            daycare=tuple(one if inside else None for one, inside in zip(pair, care)))
    # The demand starts the pairing again unless a spare Eevee is held.
    policy.demand = {196: 1}
    policy.collection['breeding'] = {'target': 133, 'parents': [[4321, [10, 9, 8, 7, 6]], [4321, [3, 4, 5, 6, 7]]],
                                     'species': [196, 132], 'duplicate': True, **extra}
    return policy, state


def test_a_boxed_hatch_ends_its_project_and_no_second_one_is_needed(real_data):
    from pokesim.gen2.breeding import journey, pairings
    policy, state = eevee_project(real_data, party=[egg(133, box=None, dvs=(2,) * 5)])
    espeon, ditto = state.daycare
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    state.party, state.stored = (lead(),), (mon(133, box=2, dvs=(2,) * 5, level=5),)
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    state.party, state.daycare = (lead(), espeon), (None, ditto)
    assert journey(policy, state, Goal).key == 'collection_breed_take_1'
    state.party, state.daycare = (lead(), espeon, ditto), (None, None)
    assert journey(policy, state, Goal) is None and policy.collection['breeding'] is None
    assert pairings(policy, state) == []


@pytest.mark.parametrize('later', ['evolved', 'gone'])
def test_a_hatch_that_evolves_or_leaves_keeps_its_project_finished(real_data, later):
    import json

    from pokesim.gen2.breeding import journey
    policy, state = eevee_project(real_data, party=[egg(133, box=None, dvs=(2,) * 5)])
    espeon, ditto = state.daycare
    before = policy.collection['breeding']
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    # collection.draft puts the old project back, so it is never edited in place.
    assert 'hatched' not in before
    # A reload between the egg and its hatch keeps the note.
    policy.collection = json.loads(json.dumps(policy.collection))
    state.party, state.daycare = (lead(), espeon), (None, ditto)
    state.stored = (mon(134, box=2, dvs=(2,) * 5, level=30),) if later == 'evolved' else ()
    assert journey(policy, state, Goal).key == 'collection_breed_take_1'


def test_a_caught_copy_does_not_end_a_duplicate_project(real_data):
    from pokesim.gen2.breeding import journey
    older, caught = mon(133, box=2, dvs=(7,) * 5), mon(133, box=2, dvs=(2,) * 5, level=40)
    policy, state = eevee_project(real_data, stored=[older])
    assert journey(policy, state, Goal).key == 'collection_hatch'
    state.stored = (older, caught)
    assert journey(policy, state, Goal).key == 'collection_hatch'
    assert not policy.collection['breeding'].get('hatched')
    # The pair's own egg ends it.
    state.party = (lead(), egg(133, box=None, dvs=(3,) * 5))
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    assert policy.collection['breeding']['hatched']


def test_a_caught_copy_still_ends_a_project_for_a_missing_target(real_data):
    from pokesim.gen2.breeding import journey
    policy, state = eevee_project(real_data, stored=[mon(133, box=2, dvs=(2,) * 5, level=40)], duplicate=False)
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'


def test_an_egg_seen_while_other_work_is_picked_is_remembered(real_data, monkeypatch):
    """A rung that is not picked loses its writes."""
    from pokesim.gen2 import breeding, collection
    policy, state = eevee_project(real_data, party=[egg(133, box=None, dvs=(2,) * 5)])
    monkeypatch.setattr(collection, 'prerequisites', lambda policy, snapshot: set())
    monkeypatch.setattr('pokesim.gen2.npc_trades.requests', lambda policy, snapshot, memory: set())
    monkeypatch.setattr(collection, 'held', lambda *args: None)
    policy.completed, policy.returned = {}, set()
    monkeypatch.setattr(collection, 'money_short', lambda policy, snapshot: (0, None))
    policy.person = lambda snapshot, key, label, map_name, script: Goal(key, label, map_name, 1, 1)
    other = Goal('other', 'Other work', 'GOLDENROD_CITY', 1, 1)
    offer, offered = collection.Rungs.offer, []

    def two_rungs(rungs, name, tier, value, frames, build, **options):
        """Only the breeding rung and an enabler, which is far cheaper."""
        if name == 'super_rod':
            offer(rungs, name, tier, value, 1, lambda: other, **options)
        elif name == 'breed':
            offer(rungs, name, tier, value, frames, lambda: offered.append(build()) or offered[-1], **options)
    monkeypatch.setattr(collection.Rungs, 'offer', two_rungs)
    assert collection.journey(policy, state, SimpleNamespace(), Goal) is other
    assert [goal.key for goal in offered] == ['collection_breed_take_0'] and policy.ladder_rung == 'super_rod'
    state.party, state.stored = (lead(),), (mon(133, box=2, dvs=(2,) * 5, level=5),)
    assert breeding.journey(policy, state, Goal).key == 'collection_breed_take_0'


def test_an_older_save_that_forgot_its_hatch_breeds_one_more_egg_and_ends(real_data):
    from pokesim.gen2.breeding import journey, pairings
    policy, state = eevee_project(real_data, stored=[mon(133, box=2, dvs=(2,) * 5, level=5)])
    espeon, ditto = state.daycare
    assert journey(policy, state, Goal).key == 'collection_hatch'
    state.party = (lead(), egg(133, box=None, dvs=(3,) * 5))
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    state.party, state.daycare = (lead(), mon(133, box=None, dvs=(3,) * 5, level=5), espeon, ditto), (None, None)
    assert journey(policy, state, Goal) is None and policy.collection['breeding'] is None
    assert pairings(policy, state) == []


def test_a_finished_project_waits_for_room_to_fetch_its_parents(real_data):
    from pokesim.gen2.breeding import BREED_KEY, journey
    from pokesim.gen2.standdown import monitor
    holders = [mon(18, box=None, moves=(19, 0, 0, 0)), mon(40, box=None, moves=(70, 0, 0, 0)),
               mon(72, box=None, moves=(148, 0, 0, 0)), mon(130, box=None, moves=(250, 0, 0, 0)),
               mon(119, box=None, moves=(127, 0, 0, 0))]
    policy, state = eevee_project(real_data, party=holders, stored=[mon(133, box=2, dvs=(2,) * 5, level=5)], hatched=True)
    espeon, ditto = state.daycare
    waits = set()
    for clock in range(0, 5000, 1000):
        policy.clock = clock
        assert journey(policy, state, Goal) is None
        assert policy.collection['breeding'] is not None
        waits.add(monitor(policy).until(BREED_KEY))
    assert len(waits) == 1
    state.party = (lead(), *holders[:4])
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    state.party, state.daycare = (lead(), *holders[:4], espeon), (None, ditto)
    assert journey(policy, state, Goal).label == 'Make room to retrieve the Day Care partner'
    state.party = (lead(), *holders[:4])
    assert journey(policy, state, Goal).key == 'collection_breed_take_1'
    state.party, state.daycare = (lead(), *holders[:4], ditto), (None, None)
    assert journey(policy, state, Goal) is None and policy.collection['breeding'] is None


def test_the_first_parent_home_in_a_full_party_is_not_left_again(real_data):
    from pokesim.gen2.breeding import arrive, journey
    from pokesim.gen2.menus import Storage
    others = [mon(species, box=None, dvs=(i,) * 5, level=50) for i, species in enumerate((143, 131, 217, 210), 2)]
    hatch = mon(133, box=None, dvs=(9,) * 5, level=5)
    policy, state = eevee_project(real_data, party=[*others, hatch], hatched=True)
    espeon, ditto = state.daycare
    policy.goal = journey(policy, state, Goal)
    assert policy.goal.key == 'collection_breed_pc'
    # The hatch is the lowest level spare.
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)
    state.party, state.stored = (lead(), *others), (mon(133, box=0, dvs=(9,) * 5, level=5),)
    assert journey(policy, state, Goal).key == 'collection_breed_take_0'
    state.party, state.daycare = (lead(), *others, espeon), (None, ditto)
    policy.goal = journey(policy, state, Goal)
    assert policy.goal.label == 'Make room to retrieve the Day Care partner'
    assert arrive(policy, state) == 'a' and policy.menu == Storage('DEPOSIT', 5, 6)
    state.party = (lead(), *others)
    assert journey(policy, state, Goal).key == 'collection_breed_take_1'


@pytest.mark.parametrize('spare', [False, True])
def test_a_party_the_pc_cannot_take_from_stands_breeding_down(real_data, spare):
    from pokesim.gen2.breeding import BREED_KEY, journey
    from pokesim.gen2.policy import Goal
    from pokesim.gen2.standdown import standing_down
    ditto, porygon2 = mon(132, 'Genderless', box=0, position=19, dvs=(1, 2, 6, 4, 1)), mon(233, 'Genderless', box=3, dvs=(2, 2, 0, 1, 14))
    holders = [mon(18, box=None, moves=(19, 0, 0, 0)), mon(40, box=None, moves=(70, 0, 0, 0)),
               mon(72, box=None, moves=(148, 0, 0, 0)), mon(130, box=None, moves=(250, 0, 0, 0)),
               mon(19 if spare else 119, box=None, moves=(33, 0, 0, 0) if spare else (127, 0, 0, 0))]
    policy, state = hatcher(real_data, [lead(), *holders], [ditto, porygon2], boxes=(20,) * 14 if spare else (5,) * 14)
    policy.collection['breeding'] = {'target': 137, 'parents': [[4321, [1, 2, 6, 4, 1]], [4321, [2, 2, 0, 1, 14]]],
                                     'species': [132, 233], 'duplicate': True}
    assert journey(policy, state, Goal) is None
    assert policy.collection['breeding'] is None and standing_down(policy, BREED_KEY)
    assert journey(policy, state, Goal) is None and policy.collection['breeding'] is None
